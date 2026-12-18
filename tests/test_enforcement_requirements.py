# Copyright (c) 2026 Salesforce, Inc.
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import yaml

from signal_harness.errors import ConfigurationError
from signal_harness.lifecycle import validate_gate_evidence
from signal_harness.state import RunStore
from signal_harness.workflow import WorkflowDefinition


def stage(evidence_type: str, requirements: dict) -> object:
    kind = "automatic" if evidence_type == "knowledge" else "pr"
    return WorkflowDefinition.from_dict(
        {
            "apiVersion": "signal-harness/v1alpha1",
            "kind": "Workflow",
            "id": "enforcement-test",
            "version": "1",
            "stages": [
                {
                    "id": "0",
                    "name": "Enforcement",
                    "objective": "Exercise opt-in evidence requirements.",
                    "activities": [],
                    "gate": {
                        "kind": kind,
                        "evidenceType": evidence_type,
                        "requirements": requirements,
                        "clearsWhen": "evidence is complete",
                    },
                }
            ],
        }
    ).stages[0]


def source(path: str = "src/main.py") -> list[dict[str, str]]:
    return [{"repo": "service-a", "path": path}]


def assurance_review(review_id: str = "doc-consistency") -> dict:
    return {
        "id": review_id,
        "status": "pass",
        "provenance": {
            "kind": "independent-agent",
            "reviewer": "agent-2",
            "implementationAuthor": "agent-1",
        },
        "revision": "0123abc",
        "reportUrl": "https://github.example/pull/1#issuecomment-1",
        "findings": [],
    }


def specification_evidence() -> dict:
    return {
        "state": "MERGED",
        "reviewDecision": "APPROVED",
        "url": "https://github.example/pull/1",
        "specification": {
            "artifact": "artifact://specification",
            "scope": "bounded feature",
            "behavior": "adds the requested behavior",
            "errorHandling": "preserves explicit failures",
            "repositoryBoundaries": ["service-a"],
            "interfaceImpact": {
                "evaluatedRepositories": ["service-a"],
                "affectedInterfaces": [],
                "summary": "No versioned interface changes.",
            },
            "interfaceDecisions": [],
            "affectedSurfaces": [
                {
                    "id": "service-behavior",
                    "kind": "behavior",
                    "ownerRepo": "service-a",
                    "evidence": source(),
                }
            ],
            "rollout": "feature flag",
            "decisions": ["preserve existing callers"],
            "openQuestions": [],
            "sourceAudit": {
                "consulted": ["service-a:spec.md"],
                "missing": [],
                "delegationFindings": [],
                "unresolvedDelegations": [],
            },
            "callerAudit": {
                "searches": ["rg 'shared_method' src"],
                "conclusion": "One caller was found and classified.",
                "inventory": [
                    {
                        "caller": "api-entrypoint",
                        "repo": "service-a",
                        "path": "src/controller.py",
                        "symbol": "fetch",
                        "evidence": source("src/controller.py"),
                    }
                ],
            },
            "callerMatrix": [
                {
                    "id": "api-entrypoint",
                    "repo": "service-a",
                    "path": "src/controller.py",
                    "symbol": "fetch",
                    "surface": "service-behavior",
                    "behavior": "calls the shared method",
                    "errorHandling": "returns a typed failure",
                    "observability": "logs the request id",
                    "evidence": source("src/controller.py"),
                }
            ],
            "literalAudit": {
                "searches": ["rg 'FeatureFlagName|X-Request-Id' specs src"],
                "literals": [
                    {
                        "id": "feature-flag",
                        "kind": "configuration",
                        "value": "FeatureFlagName",
                        "disposition": "preserved",
                        "evidence": source("spec.md"),
                    }
                ],
                "unaccounted": [],
                "conclusion": "Every named literal is frozen or superseded.",
            },
            "placementAudit": [
                {
                    "id": "shared-call-placement",
                    "repo": "service-a",
                    "path": "src/service.py",
                    "symbol": "shared_method",
                    "effect": "performs the new remote lookup",
                    "reusable": True,
                    "candidateCallers": ["api-entrypoint"],
                    "affectedCallers": ["api-entrypoint"],
                    "excludedCallers": [],
                    "rationale": "The only caller requires the new behavior.",
                    "evidence": source("src/service.py"),
                }
            ],
        },
    }


class EnforcementRequirementTests(unittest.TestCase):
    def test_profile_check_derivation_audits_every_available_command(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory))
            state = {
                "plan": {
                    "repositories": [
                        {
                            "id": "service-a",
                            "profile": {
                                "commands": {
                                    "unit": "./gradlew test",
                                    "component": "./gradlew componentTest",
                                }
                            },
                        }
                    ]
                }
            }
            evidence = {
                "taskPlan": {
                    "checkDerivation": [
                        {
                            "task": "implementation",
                            "checks": [
                                {
                                    "id": "unit",
                                    "command": "./gradlew test",
                                    "executable": True,
                                    "disposition": "required",
                                    "sources": ["repository-profile"],
                                    "evidence": source(".signal-harness/repo.yaml"),
                                }
                            ],
                        }
                    ]
                }
            }
            tasks = [{"id": "implementation", "repo": "service-a"}]

            with self.assertRaisesRegex(ConfigurationError, "profile commands mismatch"):
                store._assert_profile_check_derivation(state, evidence, tasks)

    def test_manifest_closure_must_match_repository_file_status(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "specs" / "feature" / "manifest.yaml"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                yaml.safe_dump({"feature": "fixture", "status": "stage-6"}),
                encoding="utf-8",
            )
            store = RunStore(root / "state")
            state = {
                "plan": {
                    "sponsor": "service-a",
                    "repositories": [
                        {
                            "id": "service-a",
                            "root": str(root),
                            "featureManifest": "specs/feature/manifest.yaml",
                        }
                    ],
                }
            }
            evidence = {
                "manifestClosure": {
                    "manifest": "specs/feature/manifest.yaml",
                    "status": "complete",
                    "evidence": ["git://manifest"],
                }
            }

            with self.assertRaisesRegex(ConfigurationError, "repository status=complete"):
                store._assert_manifest_closure(state, evidence)

    def test_specification_requirements_are_enforced_and_round_trip(self) -> None:
        workflow_stage = stage(
            "specification",
            {
                "callerMatrix": True,
                "literalAudit": True,
                "callerReconciliation": True,
                "placementAudit": True,
            },
        )
        self.assertEqual(
            workflow_stage.gate.requirements.as_dict(),
            {
                "callerMatrix": True,
                "literalAudit": True,
                "callerReconciliation": True,
                "placementAudit": True,
            },
        )
        evidence = specification_evidence()
        validate_gate_evidence(workflow_stage, evidence)

        del evidence["specification"]["literalAudit"]
        with self.assertRaisesRegex(ConfigurationError, "literalAudit"):
            validate_gate_evidence(workflow_stage, evidence)

    def test_caller_inventory_must_exactly_reconcile_with_matrix(self) -> None:
        workflow_stage = stage(
            "specification", {"callerMatrix": True, "callerReconciliation": True}
        )
        evidence = specification_evidence()
        evidence["specification"]["callerAudit"]["inventory"] = []

        with self.assertRaisesRegex(ConfigurationError, "caller inventory mismatch"):
            validate_gate_evidence(workflow_stage, evidence)

    def test_reusable_placement_must_classify_every_candidate_caller(self) -> None:
        workflow_stage = stage("specification", {"callerMatrix": True, "placementAudit": True})
        evidence = specification_evidence()
        evidence["specification"]["placementAudit"][0]["candidateCallers"].append(
            "unclassified-caller"
        )

        with self.assertRaisesRegex(ConfigurationError, "unknown caller"):
            validate_gate_evidence(workflow_stage, evidence)

    def test_task_plan_requires_check_derivation_and_scenario_coverage(self) -> None:
        workflow_stage = stage(
            "task-plan",
            {
                "checkDerivation": True,
                "testTraceability": True,
                "testCaseCategories": ["failure", "boundary", "observability"],
            },
        )
        evidence = {
            "state": "MERGED",
            "reviewDecision": "APPROVED",
            "url": "https://github.example/pull/2",
            "taskPlan": {
                "artifact": "artifact://task-plan",
                "tasks": [
                    {
                        "id": "implementation",
                        "repo": "service-a",
                        "requirement": "implement the behavior",
                        "dependsOn": [],
                        "surfaces": ["service-behavior"],
                        "requiredChecks": ["unit", "component"],
                        "testCases": [
                            {
                                "id": "failure",
                                "kind": "delta",
                                "requirement": "failure",
                                "traces": ["literal:flag", "surface:service-behavior"],
                            },
                            {
                                "id": "boundary",
                                "kind": "guard",
                                "requirement": "boundary",
                                "traces": ["caller:api-entrypoint"],
                            },
                            {
                                "id": "logging",
                                "kind": "guard",
                                "requirement": "log level and fields",
                                "traces": ["surface:service-behavior"],
                            },
                        ],
                    }
                ],
                "surfaceCoverage": [
                    {
                        "surface": "service-behavior",
                        "disposition": "task",
                        "task": "implementation",
                    }
                ],
                "checkDerivation": [
                    {
                        "task": "implementation",
                        "checks": [
                            {
                                "id": "unit",
                                "command": "./gradlew test",
                                "executable": True,
                                "disposition": "required",
                                "sources": ["repository-profile", "affected-surface"],
                                "evidence": source(".signal-harness/repo.yaml"),
                            },
                            {
                                "id": "component",
                                "command": "./gradlew componentTest",
                                "executable": True,
                                "disposition": "required",
                                "sources": ["changed-dependency"],
                                "evidence": source("build.gradle"),
                            },
                        ],
                    }
                ],
                "testCoverage": [
                    {
                        "task": "implementation",
                        "categories": [
                            {"id": "failure", "testCases": ["failure"]},
                            {"id": "boundary", "testCases": ["boundary"]},
                            {"id": "observability", "testCases": ["logging"]},
                        ],
                    }
                ],
            },
        }
        validate_gate_evidence(workflow_stage, evidence)

        missing_traces = {
            **evidence,
            "taskPlan": {
                **evidence["taskPlan"],
                "tasks": [
                    {
                        **evidence["taskPlan"]["tasks"][0],
                        "testCases": [
                            {
                                key: value
                                for key, value in evidence["taskPlan"]["tasks"][0]["testCases"][
                                    0
                                ].items()
                                if key != "traces"
                            },
                            *evidence["taskPlan"]["tasks"][0]["testCases"][1:],
                        ],
                    }
                ],
            },
        }
        with self.assertRaisesRegex(ConfigurationError, "requires traces"):
            validate_gate_evidence(workflow_stage, missing_traces)

        evidence["taskPlan"]["checkDerivation"][0]["checks"][1]["disposition"] = "not-applicable"
        with self.assertRaisesRegex(ConfigurationError, "locally executable"):
            validate_gate_evidence(workflow_stage, evidence)

    def test_traceability_must_cover_every_stage_zero_target(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RunStore(Path(directory))
            state = {
                "workflow": {
                    "stages": {
                        "0": {
                            "gate": {"evidenceType": "specification"},
                            "evidence": {
                                "specification": {
                                    "literalAudit": {"literals": [{"id": "flag"}]},
                                    "affectedSurfaces": [{"id": "behavior"}],
                                    "callerMatrix": [{"id": "entrypoint"}],
                                    "interfaceImpact": {"affectedInterfaces": []},
                                }
                            },
                        }
                    }
                }
            }
            evidence = {
                "taskPlan": {
                    "tasks": [
                        {
                            "id": "implementation",
                            "testCases": [
                                {
                                    "id": "case-1",
                                    "traces": [
                                        "surface:behavior",
                                        "caller:entrypoint",
                                    ],
                                }
                            ],
                        }
                    ]
                }
            }

            with self.assertRaisesRegex(ConfigurationError, "missing=.*literal:flag"):
                store._assert_test_traceability(state, evidence)

    def test_review_provenance_caps_self_review_claims(self) -> None:
        workflow_stage = stage("review", {"reviewProvenance": True})
        evidence = {
            "state": "MERGED",
            "reviewDecision": "APPROVED",
            "url": "https://github.example/pull/3",
            "review": {
                "reviewer": "agent-1",
                "criteria": [{"id": "criterion", "status": "pass", "evidence": ["diff"]}],
                "surfaces": [
                    {"id": "service-behavior", "disposition": "changed", "evidence": ["diff"]}
                ],
                "privacy": {"status": "pass", "evidence": ["privacy-review"]},
                "provenance": {
                    "kind": "self",
                    "reviewer": "agent-1",
                    "implementationAuthor": "agent-1",
                    "independent": False,
                    "evidence": ["session://agent-1"],
                },
                "assuranceClaim": "verified",
            },
        }

        with self.assertRaisesRegex(ConfigurationError, "self review cannot claim verified"):
            validate_gate_evidence(workflow_stage, evidence)
        evidence["review"]["assuranceClaim"] = "candidate"
        validate_gate_evidence(workflow_stage, evidence)

    def test_single_specification_problem_keeps_its_original_message(self) -> None:
        workflow_stage = stage("specification", {"literalAudit": True})
        evidence = specification_evidence()
        del evidence["specification"]["literalAudit"]

        with self.assertRaises(ConfigurationError) as raised:
            validate_gate_evidence(workflow_stage, evidence)
        self.assertNotIn("gate evidence problems", str(raised.exception))
        self.assertIn("literalAudit", str(raised.exception))

    def test_specification_reports_every_independent_problem_at_once(self) -> None:
        workflow_stage = stage(
            "specification",
            {"callerMatrix": True, "literalAudit": True, "placementAudit": True},
        )
        evidence = specification_evidence()
        evidence["reviewDecision"] = "REVIEW_REQUIRED"
        del evidence["specification"]["rollout"]
        del evidence["specification"]["literalAudit"]
        evidence["specification"]["openQuestions"] = ["unresolved"]

        with self.assertRaises(ConfigurationError) as raised:
            validate_gate_evidence(workflow_stage, evidence)
        message = str(raised.exception)
        self.assertRegex(message, r"^4 gate evidence problems:")
        for expected in ("reviewDecision=APPROVED", "rollout", "literalAudit", "openQuestions"):
            self.assertIn(expected, message)

    def test_dependent_sections_are_skipped_with_a_note_when_their_input_is_invalid(
        self,
    ) -> None:
        workflow_stage = stage(
            "specification",
            {"callerMatrix": True, "callerReconciliation": True, "placementAudit": True},
        )
        evidence = specification_evidence()
        evidence["specification"]["affectedSurfaces"] = []

        with self.assertRaises(ConfigurationError) as raised:
            validate_gate_evidence(workflow_stage, evidence)
        message = str(raised.exception)
        self.assertIn("callerMatrix not checked: affectedSurfaces is invalid", message)
        self.assertIn("callerAudit reconciliation not checked: callerMatrix is invalid", message)
        self.assertIn("placementAudit not checked: callerMatrix is invalid", message)

    def test_preflight_must_pass_rejects_not_applicable(self) -> None:
        workflow_stage = stage(
            "specification",
            {
                "preflightChecks": ["build-bootstrap", "integration-startup"],
                "preflightMustPass": ["integration-startup"],
            },
        )
        self.assertEqual(
            workflow_stage.gate.requirements.as_dict()["preflightMustPass"],
            ["integration-startup"],
        )
        evidence = specification_evidence()
        evidence["specification"]["repositoryPreflight"] = [
            {
                "repo": "service-a",
                "checks": [
                    {
                        "id": "build-bootstrap",
                        "status": "not-applicable",
                        "evidence": "no build tool in this repo",
                        "reason": "documentation-only repository",
                    },
                    {
                        "id": "integration-startup",
                        "status": "not-applicable",
                        "evidence": "docker not available locally",
                        "reason": "no docker",
                    },
                ],
            }
        ]
        with self.assertRaisesRegex(ConfigurationError, "service-a:integration-startup must pass"):
            validate_gate_evidence(workflow_stage, evidence)

        checks = evidence["specification"]["repositoryPreflight"][0]["checks"]
        checks[1] = {
            "id": "integration-startup",
            "status": "pass",
            "evidence": "CI build #889 ran the integration-test stage green",
        }
        validate_gate_evidence(workflow_stage, evidence)

    def test_preflight_must_pass_must_name_declared_checks(self) -> None:
        with self.assertRaisesRegex(ConfigurationError, "preflightMustPass names checks"):
            stage(
                "specification",
                {"preflightChecks": ["build-bootstrap"], "preflightMustPass": ["other"]},
            )

    def test_assurance_reviews_block_gate_until_each_named_review_passes(self) -> None:
        workflow_stage = stage("specification", {"assuranceReviews": ["doc-consistency"]})
        self.assertEqual(
            workflow_stage.gate.requirements.as_dict(),
            {"assuranceReviews": ["doc-consistency"]},
        )
        evidence = specification_evidence()
        with self.assertRaisesRegex(ConfigurationError, "requires assuranceReviews"):
            validate_gate_evidence(workflow_stage, evidence)

        evidence["assuranceReviews"] = [assurance_review("security")]
        with self.assertRaisesRegex(ConfigurationError, "missing=.*doc-consistency"):
            validate_gate_evidence(workflow_stage, evidence)

        evidence["assuranceReviews"].append(assurance_review())
        validate_gate_evidence(workflow_stage, evidence)

        evidence["assuranceReviews"].append(assurance_review())
        with self.assertRaisesRegex(ConfigurationError, "duplicate doc-consistency"):
            validate_gate_evidence(workflow_stage, evidence)

    def test_assurance_review_requires_independent_traceable_resolved_review(self) -> None:
        workflow_stage = stage("specification", {"assuranceReviews": ["doc-consistency"]})
        finding = {"id": "f1", "disposition": "addressed", "evidence": ["commit://abc1234"]}
        cases = [
            ("must pass", {"status": "fail"}),
            ("requires provenance", {"provenance": None}),
            ("provenance kind", {"provenance": {"kind": "self"}}),
            ("requires implementationAuthor", {"provenance": {"implementationAuthor": ""}}),
            ("other than the author", {"provenance": {"reviewer": "agent-1"}}),
            ("reviewed revision", {"revision": "main"}),
            ("requires reportUrl", {"reportUrl": ""}),
            ("findings as a list", {"findings": None}),
            (
                "addressed, disputed, or deferred",
                {"findings": [{**finding, "disposition": "open"}]},
            ),
            ("finding f1 requires evidence", {"findings": [{**finding, "evidence": []}]}),
            ("duplicate finding f1", {"findings": [finding, finding]}),
        ]
        for message, change in cases:
            with self.subTest(message=message):
                review = assurance_review()
                for key, value in change.items():
                    if isinstance(value, dict):
                        review[key] = {**review[key], **value}
                    else:
                        review[key] = value
                evidence = {**specification_evidence(), "assuranceReviews": [review]}
                with self.assertRaisesRegex(ConfigurationError, message):
                    validate_gate_evidence(workflow_stage, evidence)

        review = assurance_review()
        review["findings"] = [
            finding,
            {"id": "f2", "disposition": "disputed", "evidence": ["comment://reply"]},
            {"id": "f3", "disposition": "deferred", "evidence": ["W-00000001"]},
        ]
        evidence = {**specification_evidence(), "assuranceReviews": [review]}
        validate_gate_evidence(workflow_stage, evidence, policy_mode="production")

        review["reportUrl"] = "local://review"
        validate_gate_evidence(workflow_stage, evidence)
        with self.assertRaisesRegex(ConfigurationError, "requires hosted evidence"):
            validate_gate_evidence(workflow_stage, evidence, policy_mode="production")

    def test_assurance_reviews_reject_duplicate_requirements(self) -> None:
        with self.assertRaisesRegex(ConfigurationError, "assuranceReviews must not contain"):
            stage("specification", {"assuranceReviews": ["doc-consistency", "doc-consistency"]})

    def test_knowledge_requires_repository_manifest_closure(self) -> None:
        workflow_stage = stage("knowledge", {"manifestClosure": True})
        evidence = {
            "status": "pass",
            "signals": ["signal://knowledge"],
            "artifacts": ["docs/learnings.md"],
            "learningCandidates": [],
        }
        with self.assertRaisesRegex(ConfigurationError, "manifestClosure"):
            validate_gate_evidence(workflow_stage, evidence)

        evidence["manifestClosure"] = {
            "manifest": "specs/feature/sdd/change/manifest.yaml",
            "status": "complete",
            "evidence": ["git://manifest-commit"],
        }
        validate_gate_evidence(workflow_stage, evidence)


if __name__ == "__main__":
    unittest.main()
