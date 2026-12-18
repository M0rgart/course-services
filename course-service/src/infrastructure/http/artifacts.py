from urllib.parse import quote

from src.application.ports import (
    ArtifactsGateway,
    ArtifactUploadCommand,
    ExternalOperation,
    ExternalOperationStatus,
)
from src.infrastructure.http.acl import (
    decode_json,
    optional_str,
    parse_status,
    required_str,
)
from src.infrastructure.http.client import ResilientHttpClient


class HttpArtifactsGateway(ArtifactsGateway):
    def __init__(self, client: ResilientHttpClient, path: str = "/artifacts") -> None:
        self._client = client
        self._path = path

    async def submit(self, command: ArtifactUploadCommand) -> ExternalOperation:
        response = await self._client.post_json(
            self._path,
            {
                "client_reference": str(command.job_id),
                "submission_id": str(command.submission_id),
                "student_id": str(command.student_id),
                "source_url": command.source_url,
                "content_type": command.content_type,
                "checksum": command.checksum,
            },
        )
        payload = decode_json(response)
        return ExternalOperation(
            external_id=required_str(payload, "operation_id"),
            status=ExternalOperationStatus.PROCESSING,
        )

    async def get_status(self, external_id: str) -> ExternalOperation:
        response = await self._client.get(f"{self._path}/{quote(external_id, safe='')}")
        payload = decode_json(response)
        return ExternalOperation(
            external_id=external_id,
            status=parse_status(payload),
            url=optional_str(payload, "url"),
            error=optional_str(payload, "error"),
        )


class SimulatedArtifactsGateway(ArtifactsGateway):
    async def submit(self, command: ArtifactUploadCommand) -> ExternalOperation:
        return ExternalOperation(
            external_id=f"sim-artifacts-{command.job_id}",
            status=ExternalOperationStatus.PROCESSING,
        )

    async def get_status(self, external_id: str) -> ExternalOperation:
        return ExternalOperation(
            external_id=external_id,
            status=ExternalOperationStatus.PROCESSING,
        )
