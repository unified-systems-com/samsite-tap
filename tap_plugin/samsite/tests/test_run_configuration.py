"""The compliance collector on tap 0.6.4: its run configuration, the schedules and the run report.

req-samsite-collector-5, req-samsite-collector-schedule-3 and -4
(`specs/spec-samsite-compliance-collector-v0.md`). tap 0.6 runs a collector only through a run
configuration and refuses a schedule that targets a collector (req-tap-cares-runconfig-selection-1);
0.6.4 has a collector report only through its run context (req-tap-cares-run-report). sigstore_core
0.7.0's verify_bundle requires that context too (req-samsite-collector-verify-1).
"""

from __future__ import annotations

import inspect
import json
import urllib.error
import uuid
from pathlib import Path

import pytest
from tap_plugin.samsite.collectors.compliance_collector import collector as collector_module
from tap_plugin.samsite.collectors.compliance_collector.collector import SamsiteComplianceCollector
from tap_plugin.samsite.collectors.compliance_collector.manifest import load_manifest
from tap_plugin.sigstore_core import verify as sigstore_verify

from tap_cares import NOT_CONFIGURABLE
from tap_cares.collectors.base import CollectorConfig
from tap_cares.run_context import CollectionContext
from tap_cares.run_report import _scope_list

GRIFT = Path(__file__).resolve().parent.parent / "grift"
BOOT = GRIFT.parent / "boot"
REGISTRY_KEY = "samsite:samsite-compliance"
# The configurations aws_core v0.10.3 / github_core v0.15.2 seeded, which v0.10.4 / v0.15.3 delete
# (both collectors became configurable). Nothing samsite ships may target them any more.
RETIRED_CONFIGURATIONS = {
    "01a225b2-d0dc-7624-bea7-324a1034415d",
    "01a225ae-fd4f-7843-9d0e-a9bbc362c844",
    "01a225ae-fd4f-750e-8a2d-e072f026ef14",
}


def _batch(name: str) -> dict:
    return json.loads((GRIFT / name).read_text(encoding="utf-8"))["batches"][0]


def _scheduled_target(name: str) -> str:
    (target,) = [e["edge"]["to_entity_id"] for e in _batch(name)["edges"] if e["edge"]["edge_type"] == "SCHEDULED_TARGET"]
    return target


def _record(name: str) -> dict:
    return json.loads((BOOT / f"{name}.boot.json").read_text(encoding="utf-8"))


def _profile_configuration(collector: str) -> dict:
    (entry,) = [c for c in _record("samsite").get("configurations", []) if c["collector"] == collector]
    return entry


def _own_configuration() -> dict:
    (config,) = _batch("run-configuration.grift.json")["nodes"]
    return config


def test_the_collector_is_not_configurable() -> None:
    assert SamsiteComplianceCollector.RUN_CONFIGURATION is NOT_CONFIGURABLE
    assert SamsiteComplianceCollector.OVERLAP_WITHIN_CONFIGURATION is False
    assert SamsiteComplianceCollector.OVERLAP_ACROSS_CONFIGURATIONS is False


@pytest.mark.spec("req-samsite-collector-5")
def test_the_plugin_seeds_one_not_configurable_configuration_for_its_collector() -> None:
    batch = _batch("run-configuration.grift.json")
    config = _own_configuration()
    assert config["entity"]["entity_type"] == "run_configuration"
    assert config["node"]["configurability"] == "not_configurable"
    assert config["node"]["settings"] == {}
    assert config["node"]["seeded_by"] == "plugin:samsite"
    (configures,) = batch["edges"]
    assert configures["edge"]["edge_type"] == "CONFIGURES"
    assert configures["edge"]["from_entity_id"] == config["entity"]["entity_id"]
    assert configures["edge"]["to_key"] == {"entity_type": "collector", "key": {"collector_registry": REGISTRY_KEY}}


@pytest.mark.spec("req-samsite-collector-5")
def test_the_seeds_pass_core_seed_guard() -> None:
    """The check boot preflight runs over a profile's seeds (req-tap-cares-runconfig-seed-guard)."""
    from django.apps import apps

    from tap_cares.seed_guard import seed_problems

    # The AWS schedule targets the configuration the samsite record declares, so the guard is judged
    # with that record's configurations, as boot judges it.
    declared = [c["entity_id"] for c in _record("samsite")["configurations"]]
    plugins = [apps.get_app_config(slug) for slug in ("aws_core", "github_core", "samsite")]
    assert seed_problems(plugins, profile_configurations=declared) == []


@pytest.mark.spec("req-samsite-collector-schedule-3")
def test_without_the_records_configuration_the_aws_schedule_is_refused() -> None:
    """The reason the credential-free ci record leaves the aws-collector-schedule bundle out."""
    from django.apps import apps

    from tap_cares.seed_guard import seed_problems

    problems = seed_problems([apps.get_app_config(slug) for slug in ("aws_core", "samsite")])
    assert len(problems) == 1
    assert _profile_configuration("aws_core:boto3")["entity_id"] in problems[0]


@pytest.mark.spec("req-samsite-collector-schedule-3")
def test_the_compliance_schedule_targets_the_seeded_configuration() -> None:
    assert _scheduled_target("samsite-collector-schedule.grift.json") == _own_configuration()["entity"]["entity_id"]


@pytest.mark.spec("req-samsite-collector-schedule-3")
def test_the_aws_schedule_targets_the_records_boto3_configuration() -> None:
    entry = _profile_configuration("aws_core:boto3")
    assert entry["secret"] == "aws_core:boto_collector"
    assert _scheduled_target("aws-collector-schedule.grift.json") == entry["entity_id"]


# The ci record leaves this bundle out (no credential, so no AWS configuration), so the import itself
# runs here: the record's AWS configuration is created as boot creates it, then the bundle is seeded
# through the plugin seed path and its SCHEDULED_TARGET must land on that configuration.
@pytest.mark.django_db
@pytest.mark.spec("req-samsite-collector-schedule-3")
def test_the_aws_schedule_bundle_seeds_onto_the_records_configuration() -> None:
    from tap_auth.actors import BOOTLOADER, acting_as, get_builtin_actor
    from tap_cares.registry import reconcile_collector_nodes
    from tap_cares.services.run_configuration import create_run_configuration
    from tap_grid.models import Edge
    from tap_plugins.seeding import import_dimension_vocabulary, resolve_tap_plugin, seed_plugin

    entry = _profile_configuration("aws_core:boto3")
    actor = get_builtin_actor(BOOTLOADER)
    with acting_as(actor):
        import_dimension_vocabulary(actor=actor)
        reconcile_collector_nodes()
        create_run_configuration(
            component=entry["collector"],
            entity_id=uuid.UUID(entry["entity_id"]),
            name=entry["name"],
            description=entry["description"],
            settings=entry["settings"],
            reconcile_authority=entry["reconcile_authority"],
            reconcile_budget=entry["reconcile_budget"],
            seeded_by="boot_profile:samsite",
        )
        outcomes = seed_plugin(resolve_tap_plugin("samsite"), actor=actor, bundle_name="aws-collector-schedule")
    assert [o.ok for o in outcomes] == [True], [o.read_error or o.result.errors for o in outcomes]
    (edge,) = _batch("aws-collector-schedule.grift.json")["edges"]
    landed = Edge.objects.get(entity_id=uuid.UUID(edge["entity"]["entity_id"]))
    assert str(landed.to_entity_id) == entry["entity_id"]


def test_every_collector_configuration_states_that_a_run_retires_nothing() -> None:
    """tap 0.10 requires both fields on a collector configuration and fills neither in. False and 0
    keep the behaviour before they existed: a run retires nothing it no longer observes."""
    stated = [_own_configuration()["node"], *_record("samsite")["configurations"]]
    assert len(stated) == 3
    for configuration in stated:
        assert configuration["reconcile_authority"] is False
        assert configuration["reconcile_budget"] == 0


@pytest.mark.spec("req-samsite-collector-schedule-4")
def test_the_records_fire_the_configured_collectors_through_their_configurations() -> None:
    """Each credentialed fire-collector step names the configuration the record declares for it."""
    steps = {s["key"]: s for s in _record("samsite")["population"]["steps"] if s["type"] == "fire-collector"}
    for collector in ("aws_core:boto3", "github_core:github_core"):
        assert steps[collector]["configuration"] == _profile_configuration(collector)["entity_id"]


@pytest.mark.spec("req-samsite-collector-schedule-4")
def test_no_record_or_bundle_names_a_retired_configuration() -> None:
    shipped = [*BOOT.glob("*.boot.json"), *GRIFT.glob("*.grift.json")]
    assert shipped
    for path in shipped:
        text = path.read_text(encoding="utf-8")
        assert not [i for i in RETIRED_CONFIGURATIONS if i in text], path.name


@pytest.mark.spec("req-samsite-collector-schedule-4")
def test_the_ci_record_seeds_every_samsite_bundle_but_the_aws_schedule() -> None:
    import tomllib

    manifest = tomllib.loads((GRIFT.parent / "tap-plugin.toml").read_text(encoding="utf-8"))
    ci = _record("ci")
    seeded = [s.get("bundle") for s in ci["population"]["steps"] if s.get("plugin") == "samsite"]
    assert None not in seeded, "a samsite step naming no bundle would seed the AWS schedule too"
    assert seeded == [b for b in manifest["grift"] if b != "aws-collector-schedule"]
    assert "configurations" not in ci and "required_secrets" not in ci


def test_the_run_configuration_bundle_is_listed_first() -> None:
    import tomllib

    manifest = tomllib.loads((GRIFT.parent / "tap-plugin.toml").read_text(encoding="utf-8"))
    assert next(iter(manifest["grift"].values())) == "grift/run-configuration.grift.json"


def _context() -> tuple[SamsiteComplianceCollector, CollectionContext]:
    collector = SamsiteComplianceCollector(
        CollectorConfig(
            collector_entity_id=uuid.uuid7(),
            collection_job_entity_id=uuid.uuid7(),
            run_configuration_entity_id=uuid.uuid7(),
            run_configuration_history_id=1,
            run_configuration_version=1,
            settings={},
            secret_ref="",
        )
    )
    # A bare context with no job row behind it (tap#1737): it counts nothing and has no scratch.
    ctx = CollectionContext(
        collector.config, collector_class=SamsiteComplianceCollector, registry_key=REGISTRY_KEY, run=None
    )
    return collector, ctx


class _VerifyCalled(Exception):
    """Raised by the stand-in verifier once it has recorded the call, so the run stops there."""


@pytest.mark.spec("req-samsite-collector-verify-1")
def test_every_verification_is_handed_the_calling_runs_context(monkeypatch: pytest.MonkeyPatch) -> None:
    """sigstore_core 0.7.0: verify_bundle requires run_context=ctx and keeps its TUF cache in that run's scratch.

    The call is bound against the real verify_bundle's signature, so a call that omits run_context (or
    passes it positionally) fails here exactly as it would against sigstore_core 0.7.0.
    """
    manifest = load_manifest()
    assert any(a.get("bundle_path") for a in manifest["artifacts"]), "the manifest names no signed artifact"
    calls: list[inspect.BoundArguments] = []

    def fetch(url: str) -> bytes:
        return b"{}"

    def record(*args: object, **kwargs: object) -> object:
        calls.append(inspect.signature(sigstore_verify.verify_bundle).bind(*args, **kwargs))
        raise _VerifyCalled

    monkeypatch.setattr(collector_module, "_fetch", fetch)
    monkeypatch.setattr(collector_module, "verify_bundle", record)
    collector, ctx = _context()

    with pytest.raises(_VerifyCalled):
        collector.run(ctx)

    (call,) = calls
    assert call.arguments["run_context"] is ctx
    assert isinstance(call.arguments["policy"], sigstore_verify.GitHubWorkflowPolicy)
    assert call.arguments["policy"].github_repository == manifest["verification"]["github_repository"]


# The boundary-membership phase reads aws_account nodes through Gryphon, on the search_readonly connection.
@pytest.mark.django_db(transaction=True, databases=["default", "search_readonly"])
@pytest.mark.spec("req-samsite-collector-4")
def test_an_unreachable_site_fails_every_artifact_scope_and_submits_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """One plain scope per manifest artifact, each ended failed / fetch_failed; nothing to submit on an empty grid."""

    def refuse(url: str) -> bytes:
        raise urllib.error.URLError("unreachable in this test")

    submitted: list[object] = []
    monkeypatch.setattr(collector_module, "_fetch", refuse)
    collector, ctx = _context()
    monkeypatch.setattr(ctx, "submit_grift", lambda document, **_: submitted.append(document))

    collector.run(ctx)

    names = [artifact["name"] for artifact in load_manifest()["artifacts"]]
    assert _scope_list(ctx.report) == [
        {"kind": "artifact", "key": name, "status": "failed", "reason": "fetch_failed"} for name in names
    ]
    assert ctx.surfaces_declared and ctx.surfaces == []
    assert submitted == []
    assert "nothing to submit" in ctx.report.summary
