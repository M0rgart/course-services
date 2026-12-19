import asyncio
from uuid import UUID

from src.application.ports import EvaluationResult, SubmissionEvaluator


class SimulatedSubmissionEvaluator(SubmissionEvaluator):
    def __init__(self, delay_seconds: float = 0.0) -> None:
        self._delay_seconds = delay_seconds

    async def evaluate_submission(
        self, submission_id: UUID, assignment_id: UUID, mark: float
    ) -> EvaluationResult:
        if self._delay_seconds:
            await asyncio.sleep(self._delay_seconds)
        return EvaluationResult(auto_score=mark)
