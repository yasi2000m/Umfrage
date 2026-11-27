from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    event,
    false,
    func,
    inspect,
    insert,
    select,
    text,
    true,
    update,
)
from sqlalchemy.engine import Connection, Engine


BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = Path(os.getenv("SURVEY_DB_PATH", BASE_DIR / "data" / "surveys.db"))
metadata = MetaData()

surveys_table = Table(
    "surveys", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("title", Text, nullable=False),
    Column("created_at", DateTime, nullable=False, server_default=func.current_timestamp()),
    Column("active", Boolean, nullable=False, server_default=true()),
)
questions_table = Table(
    "questions", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("survey_id", Integer, ForeignKey("surveys.id", ondelete="CASCADE"), nullable=False),
    Column("question_text", Text, nullable=False),
    Column("question_type", String(20), nullable=False),
    Column("free_text", Boolean, nullable=False, server_default=false()),
    Column("position", Integer, nullable=False),
)
options_table = Table(
    "options", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("question_id", Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False),
    Column("label", Text, nullable=False),
    Column("position", Integer, nullable=False),
)
submissions_table = Table(
    "submissions", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("survey_id", Integer, ForeignKey("surveys.id", ondelete="CASCADE"), nullable=False),
    Column("submitted_at", DateTime, nullable=False, server_default=func.current_timestamp()),
)
answers_table = Table(
    "answers", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("submission_id", Integer, ForeignKey("submissions.id", ondelete="CASCADE"), nullable=False),
    Column("question_id", Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False),
    Column("option_id", Integer, ForeignKey("options.id", ondelete="CASCADE"), nullable=False),
    UniqueConstraint("submission_id", "question_id", "option_id"),
)
text_answers_table = Table(
    "text_answers", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("submission_id", Integer, ForeignKey("submissions.id", ondelete="CASCADE"), nullable=False),
    Column("question_id", Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False),
    Column("answer_text", Text, nullable=False),
    UniqueConstraint("submission_id", "question_id"),
)


def _configured_database_url() -> str:
    configured = os.getenv("DATABASE_URL", "").strip()
    if not configured:
        try:
            import streamlit as st

            configured = str(st.secrets.get("DATABASE_URL", "")).strip()
        except Exception:
            configured = ""
    if not configured:
        DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{DATABASE_PATH.as_posix()}"
    if configured.startswith("postgres://"):
        return configured.replace("postgres://", "postgresql+psycopg://", 1)
    if configured.startswith("postgresql://"):
        return configured.replace("postgresql://", "postgresql+psycopg://", 1)
    return configured


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    url = _configured_database_url()
    connect_args = {"timeout": 30} if url.startswith("sqlite") else {}
    engine = create_engine(url, pool_pre_ping=True, connect_args=connect_args)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA busy_timeout = 30000")
            cursor.close()
    return engine


def storage_backend() -> str:
    return get_engine().dialect.name


def uses_persistent_cloud_storage() -> bool:
    return storage_backend() != "sqlite"


def init_database() -> None:
    engine = get_engine()
    metadata.create_all(engine)
    column_names = {column["name"] for column in inspect(engine).get_columns("questions")}
    if "free_text" not in column_names:
        default_value = "0" if engine.dialect.name == "sqlite" else "FALSE"
        with engine.begin() as conn:
            conn.execute(text(
                "ALTER TABLE questions ADD COLUMN free_text BOOLEAN "
                f"NOT NULL DEFAULT {default_value}"
            ))


def _validate_survey_data(title: str, questions: list[dict]) -> tuple[str, list[dict]]:
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Bitte einen Titel für die Umfrage eingeben.")
    if not questions:
        raise ValueError("Bitte mindestens eine Frage erstellen.")
    clean_questions = []
    for index, question in enumerate(questions):
        question_text = str(question.get("text", "")).strip()
        question_type = question.get("type", "single")
        if not question_text:
            raise ValueError(f"Frage {index + 1} hat keinen Fragetext.")
        if question_type not in {"single", "multiple", "text"}:
            raise ValueError("Ungültiger Fragetyp.")
        answer_options = []
        if question_type != "text":
            answer_options = [
                str(value).strip() for value in question.get("options", []) if str(value).strip()
            ]
            if len(answer_options) < 2:
                raise ValueError(f"Frage {index + 1} benötigt mindestens zwei Optionen.")
            if len({value.casefold() for value in answer_options}) != len(answer_options):
                raise ValueError(f"Frage {index + 1} enthält doppelte Optionen.")
        clean_questions.append({"text": question_text, "type": question_type, "options": answer_options})
    return clean_title, clean_questions


def _insert_questions(conn: Connection, survey_id: int, questions: list[dict]) -> None:
    for position, question in enumerate(questions):
        is_text = question["type"] == "text"
        result = conn.execute(insert(questions_table).values(
            survey_id=survey_id,
            question_text=question["text"],
            question_type="single" if is_text else question["type"],
            free_text=is_text,
            position=position,
        ))
        question_id = int(result.inserted_primary_key[0])
        if not is_text:
            conn.execute(insert(options_table), [
                {"question_id": question_id, "label": label, "position": option_position}
                for option_position, label in enumerate(question["options"])
            ])


def create_survey(title: str, questions: list[dict]) -> int:
    clean_title, clean_questions = _validate_survey_data(title, questions)
    with get_engine().begin() as conn:
        result = conn.execute(insert(surveys_table).values(title=clean_title, active=True))
        survey_id = int(result.inserted_primary_key[0])
        _insert_questions(conn, survey_id, clean_questions)
    return survey_id


def update_survey(
    survey_id: int, title: str, questions: list[dict], allow_response_reset: bool = False
) -> None:
    clean_title, clean_questions = _validate_survey_data(title, questions)
    with get_engine().begin() as conn:
        if not conn.execute(select(surveys_table.c.id).where(surveys_table.c.id == survey_id)).first():
            raise ValueError("Umfrage nicht gefunden.")
        rows = conn.execute(
            select(
                questions_table.c.id,
                questions_table.c.question_text,
                questions_table.c.question_type,
                questions_table.c.free_text,
            ).where(questions_table.c.survey_id == survey_id)
            .order_by(questions_table.c.position, questions_table.c.id)
        ).mappings()
        existing_questions = []
        for row in rows:
            option_rows = conn.execute(
                select(options_table.c.label)
                .where(options_table.c.question_id == row["id"])
                .order_by(options_table.c.position, options_table.c.id)
            ).scalars()
            existing_questions.append({
                "text": row["question_text"],
                "type": "text" if row["free_text"] else row["question_type"],
                "options": list(option_rows),
            })
        conn.execute(update(surveys_table).where(surveys_table.c.id == survey_id).values(title=clean_title))
        if existing_questions == clean_questions:
            return
        count = conn.execute(
            select(func.count()).select_from(submissions_table)
            .where(submissions_table.c.survey_id == survey_id)
        ).scalar_one()
        if count and not allow_response_reset:
            raise ValueError("Bitte das Zurücksetzen der vorhandenen Antworten bestätigen.")
        conn.execute(delete(submissions_table).where(submissions_table.c.survey_id == survey_id))
        conn.execute(delete(questions_table).where(questions_table.c.survey_id == survey_id))
        _insert_questions(conn, survey_id, clean_questions)


def delete_survey(survey_id: int) -> None:
    with get_engine().begin() as conn:
        result = conn.execute(delete(surveys_table).where(surveys_table.c.id == survey_id))
        if result.rowcount == 0:
            raise ValueError("Umfrage nicht gefunden.")


def list_surveys(active_only: bool = False) -> list[dict]:
    with get_engine().connect() as conn:
        statement = select(surveys_table)
        if active_only:
            statement = statement.where(surveys_table.c.active.is_(True))
        survey_rows = conn.execute(statement.order_by(surveys_table.c.id.desc())).mappings()
        survey_list = []
        for survey_row in survey_rows:
            survey = dict(survey_row)
            question_rows = conn.execute(
                select(questions_table).where(questions_table.c.survey_id == survey["id"])
                .order_by(questions_table.c.position, questions_table.c.id)
            ).mappings()
            question_list = []
            for question_row in question_rows:
                question = dict(question_row)
                question["question_type"] = "text" if question.pop("free_text") else question["question_type"]
                option_rows = conn.execute(
                    select(options_table).where(options_table.c.question_id == question["id"])
                    .order_by(options_table.c.position, options_table.c.id)
                ).mappings()
                question["options"] = [dict(row) for row in option_rows]
                question_list.append(question)
            survey["questions"] = question_list
            survey_list.append(survey)
        return survey_list


def submit_survey(survey_id: int, answers: dict[int, list[int] | str]) -> int:
    with get_engine().begin() as conn:
        survey = conn.execute(select(surveys_table.c.id).where(
            surveys_table.c.id == survey_id, surveys_table.c.active.is_(True)
        )).first()
        if not survey:
            raise ValueError("Diese Umfrage ist nicht mehr aktiv.")
        question_rows = conn.execute(select(
            questions_table.c.id, questions_table.c.question_type, questions_table.c.free_text
        ).where(questions_table.c.survey_id == survey_id)).mappings()
        choice_answers: dict[int, list[int]] = {}
        written_answers: dict[int, str] = {}
        for question in question_rows:
            question_id = int(question["id"])
            if question["free_text"]:
                written = str(answers.get(question_id, "")).strip()
                if not written:
                    raise ValueError("Bitte jede Frage beantworten.")
                written_answers[question_id] = written
                continue
            raw_values = answers.get(question_id, [])
            selected = list(dict.fromkeys(int(value) for value in raw_values))
            if not selected:
                raise ValueError("Bitte jede Frage beantworten.")
            if question["question_type"] == "single" and len(selected) != 1:
                raise ValueError("Bei einer Einfachauswahl ist nur eine Antwort erlaubt.")
            valid_count = conn.execute(
                select(func.count()).select_from(options_table).where(
                    options_table.c.question_id == question_id,
                    options_table.c.id.in_(selected),
                )
            ).scalar_one()
            if valid_count != len(selected):
                raise ValueError("Eine ausgewählte Option ist ungültig.")
            choice_answers[question_id] = selected
        result = conn.execute(insert(submissions_table).values(survey_id=survey_id))
        submission_id = int(result.inserted_primary_key[0])
        for question_id, option_ids in choice_answers.items():
            conn.execute(insert(answers_table), [
                {"submission_id": submission_id, "question_id": question_id, "option_id": option_id}
                for option_id in option_ids
            ])
        if written_answers:
            conn.execute(insert(text_answers_table), [
                {"submission_id": submission_id, "question_id": question_id, "answer_text": answer_text}
                for question_id, answer_text in written_answers.items()
            ])
        return submission_id


def survey_results(survey_id: int) -> dict:
    with get_engine().connect() as conn:
        survey_row = conn.execute(
            select(surveys_table).where(surveys_table.c.id == survey_id)
        ).mappings().first()
        if not survey_row:
            raise ValueError("Umfrage nicht gefunden.")
        response_count = conn.execute(
            select(func.count()).select_from(submissions_table)
            .where(submissions_table.c.survey_id == survey_id)
        ).scalar_one()
        question_rows = conn.execute(
            select(questions_table).where(questions_table.c.survey_id == survey_id)
            .order_by(questions_table.c.position, questions_table.c.id)
        ).mappings()
        question_list = []
        for question_row in question_rows:
            question = dict(question_row)
            is_text = bool(question.pop("free_text"))
            question["question_type"] = "text" if is_text else question["question_type"]
            if is_text:
                rows = conn.execute(
                    select(text_answers_table.c.answer_text, submissions_table.c.submitted_at)
                    .select_from(text_answers_table.join(
                        submissions_table,
                        submissions_table.c.id == text_answers_table.c.submission_id,
                    ))
                    .where(text_answers_table.c.question_id == question["id"])
                    .order_by(submissions_table.c.submitted_at.desc(), text_answers_table.c.id.desc())
                ).mappings()
                question["results"] = []
                question["text_answers"] = [dict(row) for row in rows]
            else:
                rows = conn.execute(
                    select(
                        options_table.c.id,
                        options_table.c.label,
                        func.count(answers_table.c.id).label("votes"),
                    ).select_from(options_table.outerjoin(
                        answers_table, answers_table.c.option_id == options_table.c.id
                    )).where(options_table.c.question_id == question["id"])
                    .group_by(options_table.c.id, options_table.c.label, options_table.c.position)
                    .order_by(options_table.c.position, options_table.c.id)
                ).mappings()
                question["results"] = [dict(row) for row in rows]
                question["text_answers"] = []
            question_list.append(question)
        result = dict(survey_row)
        result["response_count"] = int(response_count)
        result["questions"] = question_list
        return result


def set_survey_active(survey_id: int, active: bool) -> None:
    with get_engine().begin() as conn:
        conn.execute(update(surveys_table).where(surveys_table.c.id == survey_id).values(active=active))
