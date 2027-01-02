"""Scoring a collection on the questions it should answer."""

from pathlib import Path
from typing import Annotated

import typer
from app.cli import theme
from app.cli.rag.shared import app, console, ensure_ready, get_rag_service
from app.i18n import lazy_t, t
from app.services.rag.evaluation import (
    QUESTIONS_FILE,
    Evaluation,
    evaluate,
    load_questions,
)
from app.services.rag.service import RAGServiceError
from rich.table import Table


@app.command("eval", help=lazy_t("rag.help_eval"))
async def eval_collection(
    questions: Annotated[
        Path,
        typer.Option("--questions", "-q", help=lazy_t("rag.opt_questions")),
    ] = Path(QUESTIONS_FILE),
    collection: Annotated[
        str,
        typer.Option("--collection", "-c", help=lazy_t("rag.opt_collection_search")),
    ] = "default",
    top_k: Annotated[
        int,
        typer.Option("--top-k", "-k", min=1, help=lazy_t("rag.opt_top_k")),
    ] = 5,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help=lazy_t("rag.opt_eval_output")),
    ] = None,
) -> None:
    try:
        asked = load_questions(questions, collection)
        await ensure_ready()
        scored = await evaluate(get_rag_service(), collection, asked, top_k)
    except (RAGServiceError, ValueError) as e:
        console.print(f"[{theme.ERROR}]{t('shared.error')}[/] {e}")
        raise typer.Exit(code=1) from None

    _show(scored)
    if output:
        output.write_text(scored.lines(), encoding="utf-8")


def _show(scored: Evaluation) -> None:
    table = Table(show_header=True, border_style="dim")
    table.add_column(t("rag.rank_column"), justify="right")
    table.add_column(t("rag.question_column"))
    table.add_column(t("rag.expected_column"))
    for answer in scored.answers:
        rank = str(answer.rank) if answer.rank else f"[{theme.ERROR}]-[/]"
        table.add_row(rank, answer.question, ", ".join(answer.expected))
    console.print(table)
    console.print(
        t(
            "rag.eval_scores",
            hit_rate=f"{scored.hit_rate:.2f}",
            mrr=f"{scored.mrr:.2f}",
            count=len(scored.answers),
        )
    )
