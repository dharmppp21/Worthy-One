from fastapi import APIRouter, Depends, Query

from app.auth import get_current_tenant
from app.storage import store

router = APIRouter(tags=["deployments"])


@router.get("/deployments")
def list_deployments(
    tenant_id: str = Depends(get_current_tenant), limit: int = Query(50, ge=1, le=500)
) -> dict:
    """Return recent deployment events.

    Filters by type in the query: taking the last N events of every type and
    keeping the deployments among them returned nothing on a busy stream.
    """
    deployments = store.list_events(tenant_id=tenant_id, limit=limit, event_type="deployment")
    return {"deployments": [e.model_dump(mode="json") for e in deployments]}
