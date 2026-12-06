---
name: colab-runtime
description: Use when work needs a GPU or TPU, or needs compute the connected services do not provide, such as training or evaluating a machine-learning model, running a notebook on a Colab accelerator, or checking or stopping a Colab session. Not for CPU-only work that runs locally.
---

# Colab runtime

Run Python scripts and notebooks on Colab accelerators through the `colab-machines` MCP tools.
Each job runs on its own session, and the session is released when the job ends. Read each
tool's schema for its parameters.

## Tools

- `start_job(script, script_args?, gpu?, tpu?, smoke?)`: starts a job for a local `.py` script
  or `.ipynb` notebook and returns a `job_id` at once. Notebooks take no `script_args`.
- `job_status(job_id)`: returns `state` (`running`, `succeeded`, `failed` or `lost`), `exit_code`,
  `reason` and the last log lines. It reads local files only and does not wait.
- `list_sessions()`: lists the sessions on the account with `state` (IDLE or BUSY) and the
  `job_id` that started each one, if any.
- `stop_session(name, confirmed?, force?)`: stops a session. Only an IDLE session stops directly.
  Any other state returns `requires_confirmation` with its `job_id` and log tail. `force=true`
  stops it at once, without asking; use it only when the owner has told you to.
  Otherwise, stop it only after the owner
  agrees, and then call again with `confirmed=true`.

## Accelerators

- Use `gpu` as one of `T4`, `L4`, `G4`, `H100`, `A100`, or `tpu` as `v5e1` or `v6e1`. Set only one.
- Omit both for CPU.
- `T4` is the cheapest GPU and fits most first runs. Move up only when the work needs more memory or speed.
- Unknown names are refused, so a typo cannot silently fall back to a larger accelerator.

## Workflow

1. Write the script or notebook in the run folder. Keep it self-contained: installs, data
   loading and output paths all inside the file.
2. Run a smoke job first: `start_job(..., smoke=true)` on a small subset of the data. A
   script receives `--smoke` and must print `BATTUTA_SMOKE_PASS` when it finishes. A notebook
   must print that line in one of its cells.
3. A full run is refused until a smoke run for the same file has passed. Once the smoke job
   reports `succeeded`, start the full run with `smoke=false`.
4. Check progress with `job_status` when asked. Do not poll in a loop.
5. Read the log tail before deciding what happens next. A `failed` job with `reason=deadline`
   hit its wall-clock limit: 10 minutes for a smoke run and 4 hours for a full run.

## Data and secrets

- Clone or download datasets inside the job, not from the local machine.
- Hugging Face tokens and other credentials come from the environment the owner configured.
  Never write a token into a script, notebook, argument, log or job record.
- Write results where the job's instructions say. Keep scripts and notebooks out of result folders.

## Recovery

- `refused: smoke`: run the smoke job for this file first.
- `unknown GPU` or `unknown TPU`: use one of the names above.
- `state: lost`: the runner stopped before writing an exit record. Check `list_sessions`, and
  stop the session only if it is still running.
- A session that stays BUSY after its job ended: check its `job_id` with `job_status` before
  stopping it.
