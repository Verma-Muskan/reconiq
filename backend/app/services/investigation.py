"""Starting, running and deciding on investigations by the agent.

A run is stored as it happens, so a page can show its steps while it is still going. A
failed run affects nothing else: no record or result is touched until a person accepts a
proposal, and that goes through the same path as a manual correction.
"""

import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.agent.runner import Case, investigate
from app.agent.tools import Toolbox, parse_field
from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.domain.enums import AgentRunStatus, BatchStatus, ProposalStatus, ProposalType
from app.llm import LLMClient
from app.models import AgentRun, AgentStep, Document
from app.repositories import agent as repository
from app.repositories import audit
from app.repositories import batches as batch_repository
from app.repositories import documents as document_repository
from app.repositories import results as result_repository
from app.schemas.agent_api import AgentRunList, AgentRunRead, AgentStatusRead
from app.schemas.result_api import RecordUpdate
from app.services import corrections
from app.services.pipeline import DocumentPipeline
from app.services.record_data import load_lines
from app.services.storage import FileStorage

logger = logging.getLogger(__name__)

INTERRUPTED = "The investigation was interrupted. Start it again."
UNEXPECTED = "An unexpected error occurred. See the server log."
NOT_CONFIGURED = (
    "The investigation agent is switched off. Set LLM_PROVIDER (groq or ollama) in .env and "
    "restart the API."
)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def agent_status(settings: Settings, llm: LLMClient | None) -> AgentStatusRead:
    if llm is None:
        return AgentStatusRead(
            enabled=False, max_steps=settings.agent_max_steps, reason=NOT_CONFIGURED
        )
    return AgentStatusRead(
        enabled=True, provider=llm.provider, model=llm.model, max_steps=settings.agent_max_steps
    )


def start(session: Session, llm: LLMClient | None, discrepancy_id: UUID) -> AgentRunRead:
    if llm is None:
        raise ConflictError(NOT_CONFIGURED)
    discrepancy = repository.get_discrepancy(session, discrepancy_id)
    if discrepancy is None:
        raise NotFoundError("Discrepancy not found.")
    result = discrepancy.result
    if not result.is_current:
        raise ConflictError("This discrepancy belongs to an older result. Open the current one.")
    batch_id = result.batch_id
    found = batch_repository.get(session, batch_id)
    if found is None or found[0].processing_status is BatchStatus.PROCESSING:
        raise ConflictError("The batch is being processed. Try again when it has finished.")
    if repository.active_run(session, discrepancy_id) is not None:
        raise ConflictError("An investigation of this discrepancy is already running.")
    run = AgentRun(
        batch_id=batch_id,
        discrepancy_id=discrepancy_id,
        status=AgentRunStatus.QUEUED,
        provider=llm.provider,
        model=llm.model,
    )
    session.add(run)
    session.commit()
    return AgentRunRead.model_validate(repository.get_run(session, run.id))


def _case(session: Session, run_id: UUID) -> tuple[Case, list[Document]]:
    run = repository.get_run(session, run_id)
    assert run is not None
    discrepancy = repository.get_discrepancy(session, run.discrepancy_id)
    if discrepancy is None:
        raise NotFoundError("Discrepancy not found.")
    documents = [d for d in document_repository.list_for_batch(session, run.batch_id) if d.doc_type]
    case = Case(
        batch_id=run.batch_id,
        description=discrepancy.description,
        rule_id=discrepancy.rule_id,
        field=discrepancy.field or "",
        line_key=discrepancy.line_key,
        expected=discrepancy.expected_value,
        actual=discrepancy.actual_value,
        documents=[
            {"id": str(d.id), "type": d.doc_type.value, "filename": d.original_filename}
            for d in documents
        ],
    )
    return case, documents


def _finish(
    session_factory: sessionmaker[Session],
    run_id: UUID,
    status: AgentRunStatus,
    *,
    finding: str | None = None,
    action: str | None = None,
    error: str | None = None,
) -> None:
    with session_factory() as session:
        run = repository.get_run(session, run_id)
        if run is None:
            return
        run.status, run.finding, run.suggested_action = status, finding, action
        run.error_message, run.finished_at = error, _now()
        session.commit()


def run(
    session_factory: sessionmaker[Session],
    storage: FileStorage,
    pipeline: DocumentPipeline,
    settings: Settings,
    run_id: UUID,
) -> None:
    """Runs in the background. Whatever happens, the run ends completed or failed."""
    try:
        with session_factory() as session:
            record = repository.get_run(session, run_id)
            if record is None or pipeline.llm is None:
                return
            record.status, record.started_at = AgentRunStatus.RUNNING, _now()
            session.commit()
            case, documents = _case(session, run_id)

            def save_step(number, tool, arguments, output, error, millis) -> None:
                session.add(
                    AgentStep(
                        run_id=run_id,
                        step_no=number,
                        tool_name=tool,
                        arguments=arguments,
                        output=output,
                        error_message=error,
                        duration_ms=millis,
                    )
                )
                session.commit()  # Visible to a page that is watching the run.

            toolbox = Toolbox(
                session,
                documents=documents,
                path_of=lambda document: storage.path(document.storage_path),
                ocr=pipeline.ocr,
                settings=settings,
                run_id=run_id,
            )
            outcome = investigate(pipeline.llm, toolbox, case, settings.agent_max_steps, save_step)
            session.commit()  # Proposals made along the way.
        if outcome.failure:
            _finish(session_factory, run_id, AgentRunStatus.FAILED, error=outcome.failure)
        else:
            _finish(
                session_factory,
                run_id,
                AgentRunStatus.COMPLETED,
                finding=outcome.finding,
                action=outcome.suggested_action,
            )
    except Exception:
        logger.exception("Investigation %s failed", run_id)
        _finish(session_factory, run_id, AgentRunStatus.FAILED, error=UNEXPECTED)


def get(session: Session, run_id: UUID) -> AgentRunRead:
    found = repository.get_run(session, run_id)
    if found is None:
        raise NotFoundError("Investigation not found.")
    return AgentRunRead.model_validate(found)


def for_batch(session: Session, batch_id: UUID) -> AgentRunList:
    """Runs for the discrepancies of the current result, newest first."""
    result = result_repository.current(session, batch_id)
    ids = [item.id for item in result.discrepancies] if result else []
    return AgentRunList(
        runs=[
            AgentRunRead.model_validate(r) for r in repository.runs_for_discrepancies(session, ids)
        ]
    )


def _apply_correction(session: Session, settings: Settings, payload: dict) -> None:
    document_id = UUID(payload["document_id"])
    record = document_repository.get_record(session, document_id)
    if record is None:
        raise ConflictError("The document no longer has extracted data.")
    if record.version != payload["record_version"]:
        raise ConflictError("The document was changed after this was proposed. Run it again.")
    line_no, name = parse_field(payload["field"])
    if line_no is None:
        update = RecordUpdate(version=record.version, header={name: payload["value"]})
    else:
        lines = load_lines(record)
        if not any(line.line_no == line_no for line in lines):
            raise ConflictError("That line no longer exists.")
        update = RecordUpdate.model_validate(
            {
                "version": record.version,
                "line_items": [
                    {**line.model_dump(mode="json"), name: payload["value"]}
                    if line.line_no == line_no
                    else line.model_dump(mode="json")
                    for line in lines
                ],
            }
        )
    corrections.update_record(session, document_id, update, settings)


def decide(session: Session, settings: Settings, proposal_id: UUID, accept: bool) -> AgentRunRead:
    proposal = repository.get_proposal(session, proposal_id)
    if proposal is None:
        raise NotFoundError("Proposal not found.")
    if proposal.status is not ProposalStatus.PENDING:
        raise ConflictError("This proposal has already been decided.")
    run_id, batch_id = proposal.run_id, proposal.run.batch_id
    if accept and proposal.proposal_type is ProposalType.FIELD_CORRECTION:
        if not proposal.verified_in_source:
            raise ConflictError("Only values found in the document can be applied.")
        # Commits on success, after which the proposal row has to be loaded again.
        _apply_correction(session, settings, proposal.payload)
        proposal = repository.get_proposal(session, proposal_id)
        assert proposal is not None
    proposal.status = ProposalStatus.ACCEPTED if accept else ProposalStatus.REJECTED
    proposal.decided_at = _now()
    audit.record(
        session,
        batch_id=batch_id,
        entity_type="agent_proposal",
        entity_id=proposal_id,
        action="agent_proposal_accepted" if accept else "agent_proposal_rejected",
        after={"type": proposal.proposal_type.value, "payload": proposal.payload},
    )
    session.commit()
    session.expire_all()
    return get(session, run_id)


def recover_interrupted(session: Session) -> int:
    runs = repository.interrupted(session)
    for item in runs:
        item.status, item.error_message, item.finished_at = (
            AgentRunStatus.FAILED,
            INTERRUPTED,
            _now(),
        )
    session.commit()
    return len(runs)
