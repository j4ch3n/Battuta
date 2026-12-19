"""Release promotion waits for a target-userspace installation of the actual assets."""

from pathlib import Path
import yaml


ROOT = Path(__file__).resolve().parents[4]


def test_release_promotion_is_gated_by_oracle_installation():
    jobs = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"]
    assert "verify-install" in jobs
    assert "verify-install" in jobs["promote"]["needs"]
    assert "prepare" in jobs["build"]["needs"]


def test_platform_bundles_build_in_parallel_from_one_wheel_set():
    jobs = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"]
    assert "wheels" in jobs["build"]["needs"]
    assert "wheels" in jobs and "prepare" in jobs["wheels"]["needs"]
    platforms = {job: {entry["platform"] for entry in jobs[job]["strategy"]["matrix"]["include"]} for job in ("build", "verify-install")}
    assert platforms["build"]
    assert platforms["verify-install"] == platforms["build"]
    assert "build" in jobs["prerelease"]["needs"]


def test_supabase_dry_runs_in_ci_and_deploys_manually_from_main():
    ci_jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    release_jobs = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"]
    supabase_wf = yaml.safe_load((ROOT / ".github/workflows/supabase-deploy.yml").read_text())

    triggers = supabase_wf.get("on") or supabase_wf[True]
    assert "workflow_dispatch" in triggers
    dry_run_input = triggers["workflow_call"]["inputs"]["dry-run"]
    assert dry_run_input["default"] is False

    ci_supabase_calls = [
        job for job in ci_jobs.values() if job.get("uses") == "./.github/workflows/supabase-deploy.yml"
    ]
    assert ci_supabase_calls
    assert all(call.get("with") == {"dry-run": True} for call in ci_supabase_calls)

    deploy = supabase_wf["jobs"]["deploy"]
    assert "inputs.dry-run" in deploy["if"]
    assert "github.event_name == 'workflow_dispatch'" in deploy["if"]
    assert "github.ref == 'refs/heads/main'" in deploy["if"]
    steps = deploy["steps"]
    dry_steps = [s for s in steps if "supabase db push --dry-run" in s.get("run", "")]
    assert len(dry_steps) == 1
    assert "inputs.dry-run" in dry_steps[0].get("if", "") and "!inputs.dry-run" not in dry_steps[0].get("if", "")

    for cmd in ("supabase db push --yes", "sync-lifecycle-settings.mjs", "supabase secrets set", "supabase functions deploy"):
        mutating = [s for s in steps if cmd in s.get("run", "")]
        assert len(mutating) == 1
        assert "!inputs.dry-run" in mutating[0].get("if", "")

    assert not any(job.get("uses") == "./.github/workflows/supabase-deploy.yml" for job in release_jobs.values())
    assert "deploy-supabase" not in release_jobs["promote"]["needs"]



def test_cloudflare_worker_deploy_is_manual_main_only_and_serialized():
    workflow = yaml.safe_load((ROOT / ".github/workflows/deploy-cloudflare-worker.yml").read_text())
    triggers = workflow.get("on") or workflow[True]
    assert list(triggers) == ["workflow_dispatch"]

    option = triggers["workflow_dispatch"]["inputs"]["option"]
    assert option["type"] == "choice"
    assert option["required"] is True
    assert option["options"]

    assert workflow["concurrency"]["group"] == "cloudflare-worker-production"
    assert workflow["concurrency"]["cancel-in-progress"] is False

    jobs = workflow["jobs"]
    assert jobs["deploy"]["environment"] == "${{ inputs.option }}-production"
    assert "verify" in jobs["deploy"]["needs"]
    for job in ("verify", "deploy"):
        assert "github.event_name == 'workflow_dispatch'" in jobs[job]["if"]
        assert "github.ref == 'refs/heads/main'" in jobs[job]["if"]

    packages_steps = [step for step in jobs["verify"]["steps"] if step.get("id") == "packages"]
    assert len(packages_steps) == 1
    case_script = packages_steps[0]["run"]
    for choice in option["options"]:
        assert f"{choice})" in case_script

    deploy_steps = jobs["deploy"]["steps"]
    assert any("git/ref/heads/main" in step.get("run", "") for step in deploy_steps)
    deploy_runs = [step["run"] for step in deploy_steps if "deploy-worker.sh" in step.get("run", "")]
    assert len(deploy_runs) == 1
    assert 'for package in $PACKAGES' in deploy_runs[0]
