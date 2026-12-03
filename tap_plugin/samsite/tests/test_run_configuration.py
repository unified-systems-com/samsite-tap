"""The compliance collector on tap 0.6.4: its run configuration, the schedules and the run report.

req-samsite-collector-5 and req-samsite-collector-schedule-3
(`specs/spec-samsite-compliance-collector-v0.md`). tap 0.6 runs a collector only through a run
configuration and refuses a schedule that targets a collector (req-tap-cares-runconfig-selection-1);
0.6.4 has a collector report only through its run context (req-tap-cares-run-report).
"""

from __future__ import annotations

import json
import urllib.error
import uuid
from pathlib import Path

import pytest
from tap_plugin.samsite.collectors.compliance_collector import collector as collector_module
from tap_plugin.samsite.collectors.compliance_collector.collector import SamsiteComplianceCollector
from tap_plugin.samsite.collectors.compliance_collector.manifest import load_manifest

from tap_cares import NOT_CONFIGURABLE
from tap_cares.collectors.base import CollectorConfig
from tap_cares.run_context import CollectionContext
from tap_cares.run_report import _scope_list

GRIFT = Path(__file__).resolve().parent.parent / "grift"
REGISTRY_KEY = "samsite:samsite-compliance"
# The boto3 collector's one not-configurable configuration, seeded by aws_core v0.10.3
# (tap_plugin/aws_core/grift/run-configuration.grift.json).
AWS_CORE_BOTO3_CONFIGURATION = "01a225b2-d0dc-7624-bea7-324a1034415d"


def _batch(name: str) -> dict:
    return json.loads((GRIFT / name).read_text(encoding="utf-8"))["batches"][0]


def _scheduled_target(name: str) -> str:
    (target,) = [e["edge"]["to_entity_id"] for e in _batch(name)["edges"] if e["edge"]["edge_type"] == "SCHEDULED_TARGET"]
    return target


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

    assert seed_problems([apps.get_app_config(slug) for slug in ("aws_core", "samsite")]) == []


@pytest.mark.spec("req-samsite-collector-schedule-3")
def test_the_compliance_schedule_targets_the_seeded_configuration() -> None:
    assert _scheduled_target("samsite-collector-schedule.grift.json") == _own_configuration()["entity"]["entity_id"]


@pytest.mark.spec("req-samsite-collector-schedule-3")
def test_the_aws_schedule_targets_aws_cores_boto3_configuration() -> None:
    assert _scheduled_target("aws-collector-schedule.grift.json") == AWS_CORE_BOTO3_CONFIGURATION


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
    ctx = CollectionContext(collector.config, collector_class=SamsiteComplianceCollector, registry_key=REGISTRY_KEY)
    return collector, ctx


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
