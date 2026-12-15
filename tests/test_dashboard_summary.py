"""Dashboard summary must match the full converter without loading deck content."""

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from landppt.database.models import (
    Base, Project, ProjectLibraryPreference, SlideData, TodoBoard, TodoStage, User,
)
from landppt.database.service import DatabaseService
from test_project_library_preferences import SessionAdapter

OUTLINE_2 = {"slides": [{"title": "a"}, {"title": "b"}]}


def _slide(project_id, index, html, metadata=None):
    return SlideData(
        project_id=project_id, slide_index=index, slide_id=f"s{index}", title=f"S{index}",
        content_type="content", html_content=html, slide_metadata=metadata,
    )


@pytest.fixture
def dashboard_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'dashboard.sqlite3'}")
    event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    specs = {
        # project_id: (updated_at, project fields)
        "complete": (10, dict(outline=OUTLINE_2)),
        "partial": (20, dict(outline=OUTLINE_2)),
        "legacy": (30, dict(slides_data=[{"html_content": "<p>legacy</p>"}])),
        "html-only": (40, dict(slides_html="<html>deck</html>")),
        "requirements": (50, dict(confirmed_requirements={"ok": True})),
        "draft": (60, dict(slides_html="   ")),
        "archived": (5, dict(status="archived", outline=OUTLINE_2)),
        "failed-cover": (15, dict()),
    }
    with Session(engine) as session:
        session.add_all([User(id=i, username=f"u{i}", password_hash="x") for i in (1, 2)])
        session.flush()
        for pid, (updated, fields) in specs.items():
            session.add(Project(
                project_id=pid, user_id=1, title=pid, topic="t", scenario="general",
                status=fields.pop("status", "draft"), updated_at=updated, created_at=0, **fields,
            ))
        session.add(Project(project_id="other-user", user_id=2, title="x", topic="t",
                            scenario="general", status="draft", updated_at=99, created_at=0))
        session.flush()
        session.add_all([
            _slide("complete", 1, "<p>second</p>"), _slide("complete", 0, "<p>first</p>"),
            _slide("partial", 0, "<p>only</p>"),
            _slide("failed-cover", 0, "<p>bad</p>", {"generation_failed": True}),
            ProjectLibraryPreference(user_id=1, project_id="complete", is_pinned=True),
        ])
        board = TodoBoard(project_id="partial", current_stage_index=0, overall_progress=0)
        session.add(board)
        session.flush()
        session.add_all([
            TodoStage(todo_board_id=board.id, project_id="partial", stage_id=stage_id,
                      stage_index=i, title=stage_id, description="", status=status, progress=0)
            for i, (stage_id, status) in enumerate([
                ("requirements_confirmation", "completed"),
                ("outline_generation", "pending"),
                ("ppt_creation", "completed"),
            ])
        ])
        session.commit()
    yield engine
    engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_summary_matches_full_converter(dashboard_db):
    with Session(dashboard_db) as session:
        service = DatabaseService(SessionAdapter(session))
        full = (await service.list_projects(page=1, page_size=100, user_id=1)).projects
        summary = await service.dashboard_summary(1, recent_limit=12, todo_limit=3)

    def view(project):
        board = project.todo_board
        return (project.status, project.cover_url, project.is_pinned,
                board and (board.overall_progress, board.current_stage_index))

    assert {p.project_id: view(p) for p in summary["recent"]} == {
        p.project_id: view(p) for p in full
    }
    assert summary["total"] == 8
    assert summary["counts"] == {
        name: sum(p.status == name for p in full) for name in ("completed", "in_progress", "draft")
    }
    statuses = {p.project_id: p.status for p in summary["recent"]}
    assert statuses == {
        "complete": "completed", "partial": "in_progress", "legacy": "completed",
        "html-only": "in_progress", "requirements": "in_progress", "draft": "draft",
        "archived": "archived", "failed-cover": "completed",
    }
    covers = {p.project_id: p.cover_url for p in summary["recent"]}
    assert covers["complete"] and covers["legacy"] and covers["failed-cover"] is None
    assert [p.project_id for p in summary["recent"]][:2] == ["complete", "draft"]
    assert [b.task_id for b in summary["todo_boards"]] == ["partial"]
    assert all(p.slides_data is None and p.slides_html is None for p in summary["recent"])
