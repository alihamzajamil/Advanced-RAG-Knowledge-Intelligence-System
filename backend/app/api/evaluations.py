"""Evaluation endpoints: datasets, presets, and runs executed in the background."""

from __future__ import annotations

from fastapi import APIRouter, Response, status
from fastapi.responses import PlainTextResponse

from app.api.dependencies import EvaluationServiceDep
from app.core.errors import ConflictError, NotFoundError
from app.models.evaluation import EvaluationRun
from app.schemas.evaluations import (
    DatasetRead,
    EvaluationCreate,
    EvaluationDetail,
    EvaluationList,
    EvaluationSummary,
    PresetRead,
)

router = APIRouter(tags=["evaluation"])


def _summary(run: EvaluationRun) -> EvaluationSummary:
    return EvaluationSummary.model_validate(run, from_attributes=True)


@router.get("/evaluation/datasets", response_model=list[DatasetRead])
def list_datasets(service: EvaluationServiceDep) -> list[DatasetRead]:
    return [DatasetRead.model_validate(d, from_attributes=True) for d in service.list_datasets()]


@router.get("/evaluation/presets", response_model=list[PresetRead])
def list_presets(service: EvaluationServiceDep) -> list[PresetRead]:
    return [PresetRead(file=p.file, config=p.config) for p in service.list_presets()]


@router.post("/evaluations", response_model=EvaluationSummary, status_code=status.HTTP_202_ACCEPTED)
def create_evaluation(body: EvaluationCreate, service: EvaluationServiceDep) -> EvaluationSummary:
    if body.config is not None:
        return _summary(service.create(body.config))
    presets = {p.file.rsplit("/", 1)[-1]: p.config for p in service.list_presets()}
    if body.preset not in presets:
        raise NotFoundError(f"Preset {body.preset} not found", details=sorted(presets))
    return _summary(service.create(presets[body.preset]))


@router.get("/evaluations", response_model=EvaluationList)
def list_evaluations(service: EvaluationServiceDep) -> EvaluationList:
    return EvaluationList(items=[_summary(r) for r in service.list_runs()])


@router.get("/evaluations/{run_id}", response_model=EvaluationDetail)
def get_evaluation(run_id: str, service: EvaluationServiceDep) -> EvaluationDetail:
    return EvaluationDetail.model_validate(service.get(run_id), from_attributes=True)


@router.get("/evaluations/{run_id}/report", response_class=PlainTextResponse)
def get_report(run_id: str, service: EvaluationServiceDep) -> PlainTextResponse:
    run = service.get(run_id)
    if run.report is None:
        raise ConflictError(f"The run is {run.status}; a report exists once it completes")
    return PlainTextResponse(run.report, media_type="text/markdown; charset=utf-8")


@router.post("/evaluations/{run_id}/cancel", response_model=EvaluationSummary)
def cancel_evaluation(run_id: str, service: EvaluationServiceDep) -> EvaluationSummary:
    return _summary(service.cancel(run_id))


@router.delete("/evaluations/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_evaluation(run_id: str, service: EvaluationServiceDep) -> Response:
    service.delete(run_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
