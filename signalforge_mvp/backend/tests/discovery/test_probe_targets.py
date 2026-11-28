"""Probe routing: reach Docker services where they answer, never probe port 0.

Before this, the prober dialled each service's advertised host, which from
inside the backend container was 127.0.0.1 or 0.0.0.0: Postgres and Redis
showed "down" while /health said both were available.
"""
from unittest.mock import MagicMock

from app.discovery.models import DiscoveredService, ProbeStatus
from app.discovery.probing import ServiceProber, _probe_targets
from app.discovery.providers.docker import _reachable_endpoints
from app.discovery.registry import ServiceRegistry


def _svc(**overrides) -> DiscoveredService:
    fields = dict(
        service_id="svc-1",
        service_name="postgres",
        service_type="database",
        endpoints=["tcp://127.0.0.1:5432"],
        host="127.0.0.1",
        discovery_source="docker",
    )
    fields.update(overrides)
    return DiscoveredService(**fields)


def test_probe_endpoints_override_the_advertised_address():
    svc = _svc(metadata={"probe_endpoints": ["tcp://172.20.0.3:5432"]})
    assert _probe_targets(svc) == [("172.20.0.3", 5432)]
    assert svc.host == "127.0.0.1"  # identity (service_name, host) is untouched


def test_port_zero_is_never_probed():
    assert _probe_targets(_svc(endpoints=["tcp://172.20.0.5:0"], host="172.20.0.5")) == []


def test_docker_reachable_endpoints_need_a_shared_network():
    ports = {"5432/tcp": None}
    networks = {"app_default": {"IPAddress": "172.20.0.3"}}
    assert _reachable_endpoints(ports, networks, {"app_default"}) == ["tcp://172.20.0.3:5432"]
    assert _reachable_endpoints(ports, networks, {"some_other_net"}) == []


async def test_service_without_a_port_is_unknown_not_down():
    registry = MagicMock(spec=ServiceRegistry)
    registry.list_services.return_value = [_svc(endpoints=["tcp://172.20.0.5:0"], host="172.20.0.5")]
    results = await ServiceProber(registry=registry).probe_all_services()
    assert [r.status for r in results] == [ProbeStatus.unknown]


async def test_probing_does_not_keep_a_vanished_service_alive():
    # The stale sweep retires services discovery stopped seeing; a probe must
    # not refresh their heartbeat, or a removed container lingers forever.
    registry = MagicMock(spec=ServiceRegistry)
    registry.list_services.return_value = [_svc(endpoints=["tcp://172.20.0.5:0"], host="172.20.0.5")]
    await ServiceProber(registry=registry).probe_all_services()
    registry.update_heartbeat.assert_not_called()
