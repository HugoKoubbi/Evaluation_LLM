---
name: ceremade-cluster-workflow
description: Maintain or troubleshoot the repository's CEREMADE Slurm scripts and job definitions. Use for sync, setup, submission, resume, generated jobs, status, or result retrieval workflows.
---

# CEREMADE Cluster Workflow

Keep laptop, login-node, and compute-node responsibilities distinct. The repository contains both the current `depthlab` submission path and a retained legacy experiment workflow.

## Select the correct path

- For a single current training run or resume, start with `cluster/submit_depth.sh` and `cluster/sbatch/depth_train.sbatch`.
- For legacy experiment matrices, treat `cluster/jobs.yaml` as the source and `cluster/make_jobs.py` as the generator for `cluster/sbatch/*.sbatch` and `cluster/submit_all.sh`.
- Use `cluster/config.sh` for shared defaults and environment overrides. Do not duplicate cluster identity, paths, resource defaults, or Hugging Face cache logic in individual scripts.
- Consult `cluster/README.md` and `cluster/SUBMISSION.md` for the selected workflow, but verify commands against the scripts because operational notes can age.

## Preserve operational invariants

- Scripts invoked from arbitrary directories should resolve the repository root before using relative paths, source `cluster/config.sh`, and validate the configured user where applicable.
- Preserve strict shell error handling and quote path and argument expansions.
- Keep CPU and GPU requests coherent across partition, GRES, device, CPU count, and model memory checks.
- Preserve resume/checkpoint signaling and dependency behavior in the current training path.
- Keep compute-node jobs offline when the workflow expects cached Hugging Face artifacts.
- Do not edit generated Slurm files as the sole source of a change. Update `cluster/jobs.yaml` or `cluster/make_jobs.py`, regenerate, and inspect the generated diff.

## Respect external effects

- Local inspection and code changes do not authorize SSH, `rsync`, downloads, job submission or cancellation, or result replacement.
- Perform those external actions only when the user's request explicitly includes them. Before submission, report the resolved host, remote directory, partition, GRES/device, time limit, and target jobs or run directory.
- Never expose credentials, private host details beyond existing configuration, or tokens in logs and responses.

## Validate safely

- Run `bash -n` on changed shell scripts and Python checks/tests relevant to generator changes.
- After changing legacy job definitions, run `python3 cluster/make_jobs.py` and inspect the generated files for resource requests, quoting, offline flags, and the intended job set.
- Prefer smoke configurations before expensive runs when execution is part of the request. For failures, inspect the specific Slurm log and exit code before changing resources or resubmitting.
