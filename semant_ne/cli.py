"""Command-line interface for semant-ne.

Entry point: ``semant-ne``

Commands
--------
process-document
    Load a document directory, prepare blocks, and optionally run LLM
    entity extraction, then write the output JSON.

validate-output
    Validate a previously produced output JSON file.

inspect-document-blocks
    Pretty-print the prepared blocks stored in an output JSON file.
"""

from __future__ import annotations

import datetime
import logging
import sys
import uuid
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console
from rich.table import Table

from semant_ne import __version__
from semant_ne.block_preparation.simple_ocr_blocks import prepare_blocks_for_page
from semant_ne.config import load_config
from semant_ne.document_loader import load_document
from semant_ne.logging_utils import configure_logging
from semant_ne.models import DocumentResult, PreparedPage, RunInfo
from semant_ne.output_writer import load_document_result, write_document_result
from semant_ne.validation import validate_output_file

app = typer.Typer(
    name="semant-ne",
    help="Named entity extraction and resolution from digitized documents.",
    add_completion=False,
)
console = Console()
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# process-document
# ---------------------------------------------------------------------------


@app.command("process-document")
def process_document(
    doc_root: Annotated[Path, typer.Option("--doc-root", help="Document directory path.")],
    output: Annotated[Path, typer.Option("--output", help="Output JSON path.")],
    doc_id: Annotated[
        Optional[str],
        typer.Option("--doc-id", help="Document ID override."),
    ] = None,
    config: Annotated[
        Optional[Path],
        typer.Option("--config", help="Config YAML path."),
    ] = None,
    update_weaviate: Annotated[
        Optional[str],
        typer.Option("--update-weaviate", help="Weaviate update mode: none|evidence|direct."),
    ] = None,
    extract: Annotated[
        bool,
        typer.Option("--extract/--no-extract", help="Run LLM entity extraction after block preparation."),
    ] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
) -> None:
    """Load a document, prepare text blocks, and optionally extract named entities."""
    configure_logging(verbose)
    cfg = load_config(config)

    # Override update mode from CLI (only when explicitly provided)
    if update_weaviate is not None:
        cfg.updates.update_weaviate = update_weaviate  # type: ignore[assignment]

    started_at = datetime.datetime.now(tz=datetime.timezone.utc).isoformat()
    run_id = f"{started_at}_{doc_id or doc_root.name}_{uuid.uuid4().hex[:8]}"

    # ------------------------------------------------------------------
    # Load document metadata
    # ------------------------------------------------------------------
    logger.info("Loading document from %s", doc_root)
    try:
        meta = load_document(doc_root, doc_id)
    except FileNotFoundError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc

    console.print(
        f"Document [bold]{meta.document_id}[/bold] — {len(meta.pages)} pages detected."
    )

    # ------------------------------------------------------------------
    # Prepare text blocks per page
    # ------------------------------------------------------------------
    prepared_pages: list[PreparedPage] = []
    warnings: list[str] = []

    for page_meta in meta.pages:
        logger.info(
            "Preparing page %s (%d/%d)", page_meta.page_id, page_meta.page_index, len(meta.pages)
        )
        try:
            blocks = prepare_blocks_for_page(
                doc_root=doc_root,
                page_id=page_meta.page_id,
                page_index=page_meta.page_index,
                pagexml_path=page_meta.pagexml_path,
                alto_path=page_meta.alto_path,
                cfg=cfg.blocks,
                language_hints=cfg.language_hints,
            )
        except ValueError as exc:
            msg = f"Page {page_meta.page_id}: {exc}"
            logger.warning(msg)
            warnings.append(msg)
            blocks = []

        prepared_pages.append(
            PreparedPage(
                page_id=page_meta.page_id,
                page_index=page_meta.page_index,
                image_path=page_meta.image_path,
                width=page_meta.width,
                height=page_meta.height,
                blocks=blocks,
            )
        )
        console.print(f"  Page {page_meta.page_index}: {len(blocks)} block(s)")

    # ------------------------------------------------------------------
    # LLM extraction (Phase 2 + 3)
    # ------------------------------------------------------------------
    from semant_ne.anchoring import anchor_mention
    from semant_ne.claim_validator import validate_and_build_claims
    from semant_ne.consolidation import FinalEntityConsolidator, python_conservative_merge
    from semant_ne.entity_policy import normalise_entity_type
    from semant_ne.ledger import EntityLedger
    from semant_ne.llm.page_extractor import LlmPageExtractor

    if extract:
        console.print("\n[bold]Running LLM entity extraction…[/bold]")
        ledger = EntityLedger()
        extractor = LlmPageExtractor(cfg.llm)
        page_summaries: list[str] = []

        for page in prepared_pages:
            try:
                page_result = extractor.extract(
                    document_meta=meta,
                    prepared_page=page,
                    entity_memory=ledger.to_llm_memory(),
                )
            except Exception as exc:  # noqa: BLE001
                msg = f"LLM extraction failed for page {page.page_id}: {exc}"
                logger.warning(msg)
                warnings.append(msg)
                continue

            # Build a block lookup
            block_by_id = {b.block_id: b for b in page.blocks}

            for mention_data in page_result.mentions:
                # Skip unknown entity types
                if not normalise_entity_type(mention_data.entity_type):
                    continue

                # Find the block; fall back to first block if missing
                block = block_by_id.get(mention_data.block_id)
                if block is None and page.blocks:
                    block = page.blocks[0]
                if block is None:
                    continue

                anchor = anchor_mention(block, mention_data)
                ledger.attach_or_create(mention_data, anchor)

            # Validate and store claims (Phase 3)
            if page_result.claims:
                valid_claims = validate_and_build_claims(
                    page_result.claims, set(ledger.entities.keys())
                )
                ledger.add_claims(valid_claims)

            if page_result.page_summary:
                ledger.record_page_summary(page.page_id, page_result.page_summary)
                page_summaries.append(page_result.page_summary)

            stats = ledger.summary_stats()
            console.print(
                f"  Page {page.page_id}: {len(page_result.mentions)} mention(s) "
                f"→ {stats['entities']} entities total"
            )

        # Phase 3: consolidation
        merge_mode = cfg.merging.mode
        if merge_mode == "python_conservative":
            n = python_conservative_merge(ledger, cfg.merging.python_merge_threshold)
            if n:
                console.print(f"  python_conservative: merged {n} entity pair(s).")

        if cfg.merging.final_consolidation:
            console.print("  Running final LLM consolidation…")
            consolidator = FinalEntityConsolidator(cfg.llm, cfg.merging)
            consolidator.consolidate(ledger)

        # Build entity summaries (Phase 3)
        ledger.build_entity_summaries()

        # ---- Phase 4: Weaviate entity resolution ----
        if cfg.updates.update_weaviate != "none" and cfg.weaviate.url:
            try:
                from semant_ne.weaviate.resolver import WeaviateEntityResolver

                console.print("\n[bold]Resolving entities against Weaviate…[/bold]")
                resolver = WeaviateEntityResolver(
                    weaviate_cfg=cfg.weaviate,
                    resolution_cfg=cfg.resolution,
                    llm_cfg=cfg.llm if cfg.resolution.use_llm_resolver else None,
                )
                resolver.resolve_all(ledger)
                stats = ledger.summary_stats()
                n_linked = sum(
                    1
                    for e in ledger.entities.values()
                    if e.resolution and e.resolution.status == "linked"
                )
                console.print(
                    f"  Resolution done: {n_linked}/{stats['entities']} entities linked."
                )
            except Exception as exc:  # noqa: BLE001
                msg = f"Weaviate resolution failed: {exc}"
                logger.warning(msg)
                warnings.append(msg)

        all_mentions = ledger.to_mention_list()
        all_claims = [c for e in ledger.entities.values() for c in e.extracted_claims]
        all_entities = ledger.to_entity_list()
        document_summary = " ".join(page_summaries) if page_summaries else None

        # ---- Phase 5: Weaviate writes ----
        weaviate_updates: list = []

        if cfg.updates.update_weaviate == "direct" and cfg.updates.create_new_entity_records:
            try:
                from semant_ne.weaviate.record_updater import WeaviateEntityRecordUpdater

                console.print("\n[bold]Creating EntityRecord objects for new entities…[/bold]")
                creator = WeaviateEntityRecordUpdater(cfg.weaviate)
                cr_logs = creator.create_new_records(meta, ledger, cfg.updates)
                weaviate_updates.extend(cr_logs)
                n_ok = sum(1 for r in cr_logs if r.status == "success")
                console.print(
                    f"  EntityRecords created: {n_ok}/{len(cr_logs)} object(s)."
                )
            except Exception as exc:  # noqa: BLE001
                msg = f"EntityRecord creation failed: {exc}"
                logger.warning(msg)
                warnings.append(msg)

        if cfg.updates.update_weaviate in ("evidence", "direct"):
            try:
                from semant_ne.weaviate.evidence_writer import WeaviateEvidenceWriter

                console.print("\n[bold]Writing entity evidence to Weaviate…[/bold]")
                writer = WeaviateEvidenceWriter(cfg.weaviate, cfg.updates)
                ev_logs = writer.write_evidence(meta, ledger, run_id, all_mentions)
                weaviate_updates.extend(ev_logs)
                n_ok = sum(1 for r in ev_logs if r.status == "success")
                console.print(f"  Evidence written: {n_ok}/{len(ev_logs)} object(s).")
            except Exception as exc:  # noqa: BLE001
                msg = f"Evidence write failed: {exc}"
                logger.warning(msg)
                warnings.append(msg)

        if cfg.updates.update_weaviate == "direct":
            try:
                from semant_ne.weaviate.record_updater import WeaviateEntityRecordUpdater

                console.print("\n[bold]Updating EntityRecord objects…[/bold]")
                updater = WeaviateEntityRecordUpdater(cfg.weaviate)
                upd_logs = updater.direct_update_records(
                    meta, ledger, cfg.updates, all_mentions, all_claims
                )
                weaviate_updates.extend(upd_logs)
                n_ok = sum(1 for r in upd_logs if r.status == "success")
                console.print(
                    f"  EntityRecord updates: {n_ok} applied, "
                    f"{sum(1 for r in upd_logs if r.status == 'skipped')} skipped, "
                    f"{sum(1 for r in upd_logs if r.status == 'failed')} failed."
                )
            except Exception as exc:  # noqa: BLE001
                msg = f"EntityRecord update failed: {exc}"
                logger.warning(msg)
                warnings.append(msg)

        console.print(
            f"\nExtraction done: [bold]{len(all_entities)}[/bold] entities, "
            f"[bold]{len(all_mentions)}[/bold] mentions."
        )
    else:
        all_mentions = []
        all_entities = []
        all_claims = []
        weaviate_updates = []
        document_summary = None

    # ------------------------------------------------------------------
    # Build and write result
    # ------------------------------------------------------------------
    finished_at = datetime.datetime.now(tz=datetime.timezone.utc).isoformat()

    result = DocumentResult(
        document_id=meta.document_id,
        run=RunInfo(
            run_id=run_id,
            started_at=started_at,
            finished_at=finished_at,
            tool_version=__version__,
            block_preparation_mode=cfg.block_preparation_mode,
            weaviate_update_mode=cfg.updates.update_weaviate,
        ),
        document_metadata=meta,
        prepared_pages=prepared_pages,
        unique_entities=all_entities,
        mentions=all_mentions,
        document_summary=document_summary,
        weaviate_updates=weaviate_updates,
        warnings=warnings,
    )

    logger.info("Writing output to %s", output)
    write_document_result(result, output)
    console.print(f"\n[green]Done.[/green] Output written to [bold]{output}[/bold]")


# ---------------------------------------------------------------------------
# validate-output
# ---------------------------------------------------------------------------


@app.command("validate-output")
def validate_output(
    input_path: Annotated[Path, typer.Option("--input", help="Path to the output JSON to validate.")],
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
) -> None:
    """Validate a semant-ne output JSON file."""
    configure_logging(verbose)
    report = validate_output_file(input_path)
    if report.ok:
        console.print(f"[green]✓[/green] {input_path} is valid.")
        for w in report.warnings:
            console.print(f"  [yellow]Warning:[/yellow] {w}")
    else:
        console.print(f"[red]✗[/red] Validation failed for {input_path}")
        for e in report.errors:
            console.print(f"  [red]Error:[/red] {e}")
        for w in report.warnings:
            console.print(f"  [yellow]Warning:[/yellow] {w}")
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# inspect-document-blocks
# ---------------------------------------------------------------------------


@app.command("inspect-document-blocks")
def inspect_document_blocks(
    input_path: Annotated[Path, typer.Option("--input", help="Path to the output JSON.")],
    page: Annotated[
        Optional[int],
        typer.Option("--page", help="Show only this page index (1-based)."),
    ] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
) -> None:
    """Pretty-print prepared blocks from an output JSON file."""
    configure_logging(verbose)
    try:
        result = load_document_result(input_path)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Error loading file:[/red] {exc}")
        raise typer.Exit(1) from exc

    pages_to_show = [
        pp for pp in result.prepared_pages if page is None or pp.page_index == page
    ]

    if not pages_to_show:
        console.print(f"No prepared pages found (requested page={page}).")
        raise typer.Exit(1)

    for pp in pages_to_show:
        console.rule(f"Page {pp.page_index} — {pp.page_id}")
        for block in pp.blocks:
            table = Table(title=f"Block {block.block_id}", show_header=False, box=None)
            table.add_column("key", style="bold")
            table.add_column("value")
            table.add_row("source", block.source)
            table.add_row("chars", str(len(block.text)))
            table.add_row("lines", str(len(block.text_lines)))
            if block.bbox:
                bb = block.bbox
                table.add_row("bbox", f"x={bb.x} y={bb.y} w={bb.w} h={bb.h}")
            console.print(table)
            console.print(block.text[:400] + ("…" if len(block.text) > 400 else ""))
            console.print()


# ---------------------------------------------------------------------------
# init-weaviate
# ---------------------------------------------------------------------------


@app.command("init-weaviate")
def init_weaviate_cmd(
    url: Annotated[str, typer.Option("--url", help="Weaviate server URL.")] = "http://localhost:8080",
    api_key: Annotated[Optional[str], typer.Option("--api-key", help="Weaviate API key.")] = None,
    grpc_host: Annotated[Optional[str], typer.Option("--grpc-host", help="gRPC host override (for Weaviate Cloud Service).")] = None,
    embeddings_model: Annotated[Optional[str], typer.Option("--embeddings-model", help="Weaviate-hosted embedding model (e.g. 'Snowflake/snowflake-arctic-embed-l-v2.0').")] = None,
    entity_record_collection: Annotated[str, typer.Option(help="EntityRecord collection name.")] = "EntityRecord",
    evidence_collection: Annotated[str, typer.Option(help="EntityDocumentEvidence collection name.")] = "EntityDocumentEvidence",
    force: Annotated[bool, typer.Option("--force/--no-force", help="Drop and recreate existing collections.")] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
) -> None:
    """Create Weaviate collections required by semant-ne (idempotent)."""
    configure_logging(verbose)
    from semant_ne.weaviate.init_collections import init_weaviate

    try:
        init_weaviate(
            url=url,
            api_key=api_key,
            grpc_host=grpc_host,
            embeddings_model=embeddings_model,
            entity_record_collection=entity_record_collection,
            evidence_collection=evidence_collection,
            force=force,
        )
        console.print("[green]Weaviate initialisation complete.[/green]")
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1) from exc


# ---------------------------------------------------------------------------
# reapply-weaviate-updates
# ---------------------------------------------------------------------------


@app.command("reapply-weaviate-updates")
def reapply_weaviate_updates(
    input_path: Annotated[Path, typer.Option("--input", help="Path to the DocumentResult JSON.")],
    config: Annotated[Optional[Path], typer.Option("--config", help="Config YAML path.")] = None,
    evidence_only: Annotated[bool, typer.Option("--evidence-only/--no-evidence-only", help="Only write evidence, no direct record updates.")] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
) -> None:
    """Re-run Weaviate writes for a previously produced DocumentResult JSON.

    Useful to retry failed writes or apply writes after updating the database.
    """
    configure_logging(verbose)
    cfg = load_config(config)

    try:
        result = load_document_result(input_path)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Error loading file:[/red] {exc}")
        raise typer.Exit(1) from exc

    from semant_ne.ledger import EntityLedger

    # Rebuild a minimal ledger from the stored entities
    ledger = EntityLedger()
    for entity in result.unique_entities:
        ledger.entities[entity.local_entity_id] = entity

    run_id = result.run.run_id if result.run else "reapply"
    mode = "evidence" if evidence_only else "direct"

    all_weaviate_updates: list = []

    # Phase 5a: evidence
    try:
        from semant_ne.weaviate.evidence_writer import WeaviateEvidenceWriter

        console.print("[bold]Writing entity evidence…[/bold]")
        cfg.updates.write_entity_document_evidence = True
        writer = WeaviateEvidenceWriter(cfg.weaviate, cfg.updates)
        ev_logs = writer.write_evidence(result.document_metadata, ledger, run_id, result.mentions)
        all_weaviate_updates.extend(ev_logs)
        n_ok = sum(1 for r in ev_logs if r.status == "success")
        console.print(f"  Evidence: {n_ok}/{len(ev_logs)} written.")
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Evidence write failed:[/red] {exc}")

    # Phase 5b: direct updates
    if mode == "direct":
        try:
            from semant_ne.weaviate.record_updater import WeaviateEntityRecordUpdater

            console.print("[bold]Updating EntityRecord objects…[/bold]")
            cfg.updates.direct_update_entity_record = True
            updater = WeaviateEntityRecordUpdater(cfg.weaviate)
            all_claims = [c for e in ledger.entities.values() for c in e.extracted_claims]
            upd_logs = updater.direct_update_records(
                result.document_metadata, ledger, cfg.updates, result.mentions, all_claims
            )
            all_weaviate_updates.extend(upd_logs)
            n_ok = sum(1 for r in upd_logs if r.status == "success")
            n_skip = sum(1 for r in upd_logs if r.status == "skipped")
            n_fail = sum(1 for r in upd_logs if r.status == "failed")
            console.print(f"  EntityRecord: {n_ok} applied, {n_skip} skipped, {n_fail} failed.")
        except Exception as exc:  # noqa: BLE001
            console.print(f"[red]EntityRecord update failed:[/red] {exc}")

    console.print(
        f"\n[green]Done.[/green] {len(all_weaviate_updates)} Weaviate update(s) attempted."
    )


# ---------------------------------------------------------------------------
# version command
# ---------------------------------------------------------------------------


@app.command("version")
def version() -> None:
    """Print the installed semant-ne version."""
    console.print(__version__)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    app()


if __name__ == "__main__":
    main()
