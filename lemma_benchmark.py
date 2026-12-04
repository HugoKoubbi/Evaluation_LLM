"""Lemma-proving benchmark: prompts, generation storage, and Lean verification.

Layout under ``datasets/lemma_proving/``::

    ceremade_lemmas.json                  informal tasks (context + statement)
    formal/<task_id>.lean                 benchmark-owned Lean statement ending in ``sorry``
    generations/<model>/<task_id>.lean    a model's Lean proof (checked automatically)
    generations/<model>/<task_id>.md      a natural-language proof (stored, not checked)
    verification_results.csv              written by ``verify``

A Lean generation is accepted only if

1. it compiles against Mathlib in the ``lean/`` Lake project,
2. it declares the formal theorem's name with a type definitionally equal to the
   benchmark statement, which is elaborated *before* any submission code, and
3. ``#print axioms`` reports only ``propext``, ``Classical.choice``, ``Quot.sound``
   (so ``sorry``, ``native_decide`` and new axioms are rejected).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence


REPOSITORY_ROOT = Path(__file__).resolve().parent
BENCHMARK_DIR = REPOSITORY_ROOT / "datasets" / "lemma_proving"
DEFAULT_DATASET = BENCHMARK_DIR / "ceremade_lemmas.json"
FORMAL_DIR = BENCHMARK_DIR / "formal"
GENERATIONS_DIR = BENCHMARK_DIR / "generations"
RESULTS_FILE = BENCHMARK_DIR / "verification_results.csv"
JUDGMENTS_DIR = BENCHMARK_DIR / "judgments"
JUDGMENT_RESULTS_FILE = BENCHMARK_DIR / "judgment_results.csv"
LEAN_PROJECT = REPOSITORY_ROOT / "lean"

STANDARD_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})
TARGET_NAME = "_benchmark_target"
LEAN_SUFFIXES = {".lean"}
TEXT_SUFFIXES = {".md", ".txt", ".tex"}


# --------------------------------------------------------------------------- dataset


def load_dataset(path: Path) -> list[dict[str, Any]]:
    """Load and validate proof tasks from a JSON array or JSON Lines file."""
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}: invalid JSON: {error.msg}") from error
        if not isinstance(data, list):
            raise ValueError(f"{path}: JSON dataset must be an array of objects")
        records = data
    elif path.suffix.lower() == ".jsonl":
        records = []
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as error:
                raise ValueError(f"{path}:{line_number}: invalid JSON: {error.msg}") from error
    else:
        raise ValueError(f"{path}: dataset must use the .json or .jsonl extension")

    seen_ids: set[str] = set()
    for record_number, record in enumerate(records, 1):
        location = f"{path}:record {record_number}"
        if not isinstance(record, dict):
            raise ValueError(f"{location}: each record must be a JSON object")
        for required in ("id", "task", "context", "statement"):
            if required not in record:
                raise ValueError(f"{location}: missing required field {required!r}")

        task_id = record["id"]
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError(f"{location}: 'id' must be a non-empty string")
        if task_id in seen_ids:
            raise ValueError(f"{location}: duplicate task id {task_id!r}")
        seen_ids.add(task_id)

        if record["task"] != "prove":
            raise ValueError(f"{location}: task must be 'prove'")
        context = record["context"]
        if isinstance(context, str):
            valid_context = bool(context.strip())
        else:
            valid_context = (
                isinstance(context, list)
                and bool(context)
                and all(isinstance(part, str) and part.strip() for part in context)
            )
        if not valid_context:
            raise ValueError(f"{location}: 'context' must be a non-empty string or list of strings")
        if not isinstance(record["statement"], str) or not record["statement"].strip():
            raise ValueError(f"{location}: 'statement' must be a non-empty string")
        if "source" in record and not isinstance(record["source"], dict):
            raise ValueError(f"{location}: 'source' must be a JSON object")
        if "contributor" in record and (
            not isinstance(record["contributor"], str) or not record["contributor"].strip()
        ):
            raise ValueError(f"{location}: 'contributor' must be a non-empty string")

    if not records:
        raise ValueError(f"{path}: dataset contains no records")
    return records


def _find_task(records: list[dict[str, Any]], task_id: str) -> dict[str, Any]:
    for record in records:
        if record["id"] == task_id:
            return record
    raise ValueError(f"unknown task id {task_id!r}")


# --------------------------------------------------------------------------- formal statements


@dataclass(frozen=True)
class FormalStatement:
    task_id: str
    theorem_name: str
    imports: list[str]
    body: str  # everything after the imports, theorem renamed to TARGET_NAME
    text: str  # the original file, shown to models


_IMPORT_RE = re.compile(r"^\s*import\s+\S+")
_THEOREM_RE = re.compile(r"^(theorem|lemma)\s+([^\s(:{\[]+)", re.MULTILINE)


def split_imports(source: str) -> tuple[list[str], str]:
    """Split leading ``import`` lines (and blank/comment lines between them) from the rest."""
    lines = source.splitlines()
    imports: list[str] = []
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if _IMPORT_RE.match(lines[index]):
            imports.append(stripped)
        elif stripped and not stripped.startswith("--"):
            break
        index += 1
    return imports, "\n".join(lines[index:])


def load_formal_statement(task_id: str, formal_dir: Path = FORMAL_DIR) -> FormalStatement:
    path = formal_dir / f"{task_id}.lean"
    if not path.exists():
        raise FileNotFoundError(f"no formal statement at {path}")
    text = path.read_text(encoding="utf-8")
    imports, body = split_imports(text)
    theorems = _THEOREM_RE.findall(body)
    if len(theorems) != 1:
        raise ValueError(f"{path}: must declare exactly one theorem, found {len(theorems)}")
    if not re.search(r"\bsorry\s*$", body):
        raise ValueError(f"{path}: the formal statement must end with 'sorry'")
    name = theorems[0][1]
    renamed = _THEOREM_RE.sub(f"theorem {TARGET_NAME}", body, count=1)
    return FormalStatement(task_id, name, imports, renamed, text)


# --------------------------------------------------------------------------- prompts


def build_prompt(record: dict[str, Any], formal: FormalStatement | None = None) -> str:
    """Build a model-facing prompt without source or proof-reference metadata."""
    context = record["context"]
    if isinstance(context, list):
        context = "\n".join(context)
    informal = (
        f"Context:\n{context.strip()}\n\n"
        f"Statement to prove:\n{record['statement'].strip()}"
    )
    if formal is None:
        return (
            "Prove the following mathematical statement rigorously. Use the supplied "
            "context, state any needed intermediate steps, and return only the proof.\n\n"
            + informal
        )
    return (
        "Prove the Lean 4 theorem below using Mathlib (Lean v4.28.0, Mathlib v4.28.0). "
        "The informal task is given for orientation; the Lean statement is what must be "
        "proved, and it may cover only part of the informal task.\n\n"
        "Requirements:\n"
        f"- Return one complete Lean file containing `theorem {formal.theorem_name}` "
        "with exactly the statement shown (same name, hypotheses and conclusion).\n"
        "- Replace `sorry` with a proof. You may add auxiliary lemmas before it.\n"
        "- Do not use `sorry`, `admit`, `axiom`, or `native_decide`.\n"
        "- Return only the Lean code, in a single ```lean block.\n\n"
        f"{informal}\n\nLean statement:\n```lean\n{formal.text.strip()}\n```"
    )


def extract_lean_code(text: str) -> str:
    """Return the last ```lean fenced block of a model response, or the text itself."""
    blocks = re.findall(r"```(?:lean4?|Lean)?[ \t]*\n(.*?)```", text, flags=re.DOTALL)
    return blocks[-1] if blocks else text


# --------------------------------------------------------------------------- verification


@dataclass
class VerificationResult:
    task_id: str
    model: str
    path: str
    status: str
    detail: str = ""
    axioms: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def verified(self) -> bool:
        return self.status == "verified"


_DIAGNOSTIC_RE = re.compile(r"^(?:.*?):(\d+):(\d+): (error|warning|info)\b(.*)$", re.MULTILINE)
_AXIOMS_RE = re.compile(r"'([^']+)' depends on axioms: \[([^\]]*)\]")
_NO_AXIOMS_RE = re.compile(r"'([^']+)' does not depend on any axioms")


def _lake() -> str:
    lake = shutil.which("lake") or str(Path.home() / ".elan" / "bin" / "lake")
    if not Path(lake).exists():
        raise FileNotFoundError("Lean's 'lake' was not found; install elan (https://lean-lang.org)")
    return lake


def assemble_check_file(formal: FormalStatement, submission: str) -> tuple[str, int, int]:
    """Build the file Lean compiles.

    Returns the source plus the first line of the submission body and of the check block
    (1-based), so errors can be attributed to the submission or to the statement check.
    """
    sub_imports, sub_body = split_imports(submission)
    imports = list(dict.fromkeys(formal.imports + sub_imports))
    head = "\n".join(imports) + "\n\n" + formal.body.rstrip() + "\n\n"
    head += "-- ===== submission =====\n"
    body_start = head.count("\n") + 1
    check = (
        "\n\n-- ===== benchmark check =====\n"
        f"example : type_of% @{TARGET_NAME} := @{formal.theorem_name}\n"
        f"#print axioms {formal.theorem_name}\n"
    )
    source = head + sub_body.rstrip()
    check_start = source.count("\n") + 1 + 3  # blank line, header comment, then `example`
    return source + check, body_start, check_start


def verify_lean_submission(
    formal: FormalStatement,
    submission: str,
    *,
    model: str = "",
    path: str = "",
    timeout: int = 600,
    lean_project: Path = LEAN_PROJECT,
) -> VerificationResult:
    result = VerificationResult(formal.task_id, model, path, status="error")
    if not submission.strip():
        result.status, result.detail = "empty", "empty submission"
        return result
    if not (lean_project / ".lake" / "packages" / "mathlib").exists():
        result.detail = f"Mathlib is not set up in {lean_project}; run `lake exe cache get` there"
        return result

    source, body_start, check_start = assemble_check_file(formal, submission)
    with tempfile.TemporaryDirectory(prefix="lemma-check-") as tmp:
        check_path = Path(tmp) / "Check.lean"
        check_path.write_text(source, encoding="utf-8")
        started = time.monotonic()
        try:
            completed = subprocess.run(
                [_lake(), "env", "lean", str(check_path)],
                cwd=lean_project,
                capture_output=True,
                text=True,
                timeout=timeout,
                env={**os.environ, "LEAN_NUM_THREADS": os.environ.get("LEAN_NUM_THREADS", "4")},
            )
        except subprocess.TimeoutExpired:
            result.status, result.detail = "timeout", f"Lean did not finish in {timeout}s"
            result.seconds = round(time.monotonic() - started, 1)
            return result
        result.seconds = round(time.monotonic() - started, 1)

    output = (completed.stdout + "\n" + completed.stderr).strip()
    errors = [m for m in _DIAGNOSTIC_RE.finditer(output) if m.group(3) == "error"]
    submission_errors = [m for m in errors if int(m.group(1)) < check_start]
    check_errors = [m for m in errors if int(m.group(1)) >= check_start]

    boundaries = sorted(
        [m.start() for m in _DIAGNOSTIC_RE.finditer(output)]
        + [m.start() for m in re.finditer(r"^'[^']+' (?:depends|does not depend)", output, re.MULTILINE)]
        + [len(output)]
    )

    def describe(matches: list[re.Match[str]]) -> str:
        first = matches[0]
        line = int(first.group(1))
        if line >= check_start:
            where = "benchmark check"
        elif line >= body_start:
            where = f"submission line {line - body_start + 1}"
        else:
            where = "imports"
        end = next(b for b in boundaries if b > first.start())
        snippet = re.sub(r"^.*?:\d+:\d+: error:\s*", "", output[first.start():end])
        return f"{where}: {snippet.strip()[:600]}"

    if submission_errors:
        result.status, result.detail = "compile_error", describe(submission_errors)
        return result
    if check_errors:
        result.status = "statement_mismatch"
        result.detail = (
            f"theorem `{formal.theorem_name}` is missing or its type differs from the "
            f"benchmark statement: {describe(check_errors)}"
        )
        return result
    if completed.returncode != 0:
        result.detail = output[-600:] or f"Lean exited with status {completed.returncode}"
        return result

    match = _AXIOMS_RE.search(output)
    if match:
        result.axioms = [a.strip() for a in match.group(2).split(",") if a.strip()]
    elif not _NO_AXIOMS_RE.search(output):
        result.detail = "could not read `#print axioms` output"
        return result
    extra = sorted(set(result.axioms) - STANDARD_AXIOMS)
    if extra:
        result.status = "uses_sorry" if "sorryAx" in extra else "nonstandard_axioms"
        result.detail = "depends on " + ", ".join(extra)
        return result
    result.status = "verified"
    return result


def discover_generations(
    generations_dir: Path | None = None,
    *,
    task_id: str | None = None,
    model: str | None = None,
) -> list[tuple[str, str, Path]]:
    """Return ``(model, task_id, path)`` for every stored generation."""
    generations_dir = generations_dir or GENERATIONS_DIR
    found = []
    if not generations_dir.exists():
        return found
    for path in sorted(generations_dir.glob("*/*")):
        if not path.is_file() or path.suffix not in LEAN_SUFFIXES | TEXT_SUFFIXES:
            continue
        gen_model, gen_task = path.parent.name, path.stem
        if (task_id and gen_task != task_id) or (model and gen_model != model):
            continue
        found.append((gen_model, gen_task, path))
    return found


def verify_generations(
    generations: list[tuple[str, str, Path]],
    *,
    formal_dir: Path = FORMAL_DIR,
    timeout: int = 600,
) -> list[VerificationResult]:
    results = []
    for model, task_id, path in generations:
        shown = str(path.relative_to(REPOSITORY_ROOT)) if path.is_relative_to(REPOSITORY_ROOT) else str(path)
        if path.suffix in TEXT_SUFFIXES:
            results.append(VerificationResult(task_id, model, shown, "not_machine_checkable",
                                              "natural-language proof; needs human or LLM-judge review"))
            continue
        try:
            formal = load_formal_statement(task_id, formal_dir)
        except (FileNotFoundError, ValueError) as error:
            results.append(VerificationResult(task_id, model, shown, "no_formal_statement", str(error)))
            continue
        submission = extract_lean_code(path.read_text(encoding="utf-8"))
        results.append(verify_lean_submission(formal, submission, model=model, path=shown, timeout=timeout))
    return results


def write_results(results: list[VerificationResult], path: Path = RESULTS_FILE) -> None:
    """Merge results into the CSV, replacing earlier rows for the same file."""
    rows: dict[str, dict[str, str]] = {}
    if path.exists():
        with path.open(encoding="utf-8", newline="") as handle:
            rows = {row["path"]: row for row in csv.DictReader(handle)}
    checked_at = time.strftime("%Y-%m-%d %H:%M")
    for result in results:
        rows[result.path] = {
            "task_id": result.task_id,
            "model": result.model,
            "status": result.status,
            "axioms": " ".join(result.axioms),
            "seconds": f"{result.seconds:g}",
            "checked_at": checked_at,
            "path": result.path,
            "detail": result.detail.replace("\n", " ")[:500],
        }
    fields = ["task_id", "model", "status", "axioms", "seconds", "checked_at", "path", "detail"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for key in sorted(rows, key=lambda k: (rows[k]["task_id"], rows[k]["model"])):
            writer.writerow(rows[key])


# --------------------------------------------------------------------------- CLI


def _shown(path: Path) -> str:
    return str(path.relative_to(REPOSITORY_ROOT)) if path.is_relative_to(REPOSITORY_ROOT) else str(path)


GENERATION_SUMMARY_FILE = BENCHMARK_DIR / "generation_summary.csv"


def _generate_command(args: argparse.Namespace) -> int:
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from dotenv import load_dotenv

    import lemma_generate
    from paper_review.config import Settings
    from paper_review.providers import OPENMATH_MODELS

    load_dotenv(REPOSITORY_ROOT / ".env")
    records = load_dataset(args.dataset)
    tasks = records if args.all_tasks else [_find_task(records, t) for t in args.task_ids]
    if args.lean:
        missing = [r["id"] for r in tasks if not (FORMAL_DIR / f"{r['id']}.lean").exists()]
        if missing and not args.all_tasks:
            raise ValueError(f"no formal statement for: {', '.join(missing)}")
        tasks = [r for r in tasks if r["id"] not in missing]
    factory = lemma_generate.ProviderFactory(Settings.from_env())
    names = list(OPENMATH_MODELS) if args.all_models else (args.models or [None])
    providers = [factory.build(args.provider, name) for name in names]
    suffix = "lean" if args.lean else "md"

    lock = threading.Lock()
    counts = {"saved": 0, "kept": 0, "failed": 0, "truncated": 0, "no_pdf": 0}

    def log(status: str, slug: str, task_id: str, extra: str = "") -> None:
        with lock:
            print(f"{status:<10} {slug:<36} {task_id}{extra}", flush=True)

    def run_model(provider) -> None:
        slug = lemma_generate.model_slug(provider.model)
        for record in tasks:
            target = GENERATIONS_DIR / slug / f"{record['id']}.{suffix}"
            if target.exists() and not args.force:
                log("kept", slug, record["id"])
                with lock:
                    counts["kept"] += 1
                continue
            formal = load_formal_statement(record["id"]) if args.lean else None
            log("start", slug, record["id"])
            try:
                meta = lemma_generate.generate_proof(
                    provider, record, build_prompt(record, formal),
                    lean=args.lean, out_dir=target.parent, extract_lean_code=extract_lean_code,
                )
            except Exception as error:  # network, HTTP, or empty response: move on
                log("FAILED", slug, record["id"], f"\n    {type(error).__name__}: {str(error)[:300]}")
                with lock:
                    counts["failed"] += 1
                continue
            notes = [f"{meta['seconds']:g}s"]
            if meta["truncated"]:
                notes.append("TRUNCATED")
            if not args.lean and not meta.get("pdf_file"):
                notes.append(f"no PDF: {meta.get('render_error', '')[:120]}")
            elif meta.get("render_warnings"):
                notes.append("PDF with LaTeX warnings")
            log("saved", slug, record["id"], "  (" + "; ".join(notes) + ")")
            with lock:
                counts["saved"] += 1
                counts["truncated"] += bool(meta["truncated"])
                counts["no_pdf"] += (not args.lean and not meta.get("pdf_file"))

    jobs = max(1, min(args.jobs, len(providers)))
    print(f"{len(providers)} model(s) x {len(tasks)} task(s); {jobs} model(s) in parallel", flush=True)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(run_model, providers))

    rows = lemma_generate.write_summary(GENERATIONS_DIR, GENERATION_SUMMARY_FILE)
    print(
        f"Done: {counts['saved']} saved, {counts['kept']} already existed, {counts['failed']} failed, "
        f"{counts['truncated']} truncated, {counts['no_pdf']} without PDF. "
        f"Summary of {rows} proof(s): {_shown(GENERATION_SUMMARY_FILE)}"
    )
    return 1 if counts["failed"] else 0


def _render_command(args: argparse.Namespace) -> int:
    """(Re)build the PDF of stored written proofs, e.g. after adding one by hand."""
    import lemma_generate

    records = {r["id"]: r for r in load_dataset(args.dataset)}
    failures = 0
    for model, task_id, path in discover_generations(task_id=args.task_id, model=args.model):
        if path.suffix != ".md":
            continue
        if task_id not in records:
            print(f"{'unknown':<10} {model:<36} {task_id}")
            continue
        meta_path = path.with_suffix(".json")
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {"model": model}
        status = lemma_generate.render_pdf(records[task_id], path, meta)
        if meta_path.exists():
            meta.update(status)
            lemma_generate.write_metadata(meta_path, meta)
        if status["pdf_file"]:
            note = "  (LaTeX warnings)" if status["render_warnings"] else ""
            print(f"{'rendered':<10} {model:<36} {task_id}{note}")
        else:
            failures += 1
            print(f"{'FAILED':<10} {model:<36} {task_id}\n    {status['render_error']}")
    lemma_generate.write_summary(GENERATIONS_DIR, GENERATION_SUMMARY_FILE)
    return 1 if failures else 0


def _judge_command(args: argparse.Namespace) -> int:
    from dotenv import load_dotenv

    import lemma_judge

    load_dotenv(REPOSITORY_ROOT / ".env")
    records = {r["id"]: r for r in load_dataset(args.dataset)}
    if args.file:
        path = args.file.resolve()
        generations = [(path.parent.name, path.stem, path)]
    else:
        generations = discover_generations(task_id=args.task_id, model=args.model)
    generations = [g for g in generations if g[2].suffix in TEXT_SUFFIXES]
    if not generations:
        print("No natural-language proofs (.md/.txt/.tex) found to judge.")
        return 1

    provider = lemma_judge.judge_provider(args.provider, args.judge_model)
    slug = lemma_judge.judge_slug(provider)
    print(f"Judge: {provider.name} / {getattr(provider, 'model', '?')}")
    results, failures = [], 0
    for model, task_id, path in generations:
        output = JUDGMENTS_DIR / slug / model / f"{task_id}.json"
        if output.exists() and not args.force:
            previous = json.loads(output.read_text(encoding="utf-8"))
            if (previous.get("proof_sha256") == lemma_judge.sha256(path.read_bytes()).hexdigest()
                    and previous.get("rubric_version") == lemma_judge.RUBRIC_VERSION):
                print(f"{'(cached) ' + previous['verdict']:<22} {model:<24} {task_id}")
                results.append(previous)
                continue
        if task_id not in records:
            print(f"{'unknown_task':<22} {model:<24} {task_id}")
            failures += 1
            continue
        try:
            result = lemma_judge.judge_proof(
                records[task_id], path, provider,
                root=REPOSITORY_ROOT, output=output, generation_model=model,
            )
        except Exception as error:  # network, HTTP, or malformed judge output
            print(f"{'judge_failed':<22} {model:<24} {task_id}\n    {error}")
            failures += 1
            continue
        results.append(result)
        if model == slug:
            print(f"    WARNING: {model} judged its own proof")
        flag = "PASS" if result["passed"] else "FAIL"
        note = "  (verdict contradicts its own major issues)" if result["inconsistent"] else ""
        print(f"{result['verdict']:<22} {model:<24} {task_id}  {flag}{note}")
        first = result.get("first_error")
        if first:
            print(f"    first error: {first.get('quote', '')!r}: {first['explanation']}")
        print(f"    {result['summary']}")
    if results:
        lemma_judge.write_judgment_summary(results, JUDGMENT_RESULTS_FILE)
        print(f"Saved to {_shown(JUDGMENT_RESULTS_FILE)} and {_shown(JUDGMENTS_DIR / slug)}/")
    return 1 if failures else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lemma-proving benchmark tools.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("validate", help="validate dataset structure and formal statements")
    p.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)

    p = sub.add_parser("list", help="list tasks, contributors, and which have a Lean statement")
    p.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)

    p = sub.add_parser("prompt", help="print a model prompt for one task")
    p.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    p.add_argument("--id", required=True, dest="task_id")
    p.add_argument("--lean", action="store_true", help="ask for a Lean proof of the formal statement")

    p = sub.add_parser("verify", help="check stored generations and update the results CSV")
    p.add_argument("--task", dest="task_id")
    p.add_argument("--model")
    p.add_argument("--file", type=Path, help="check one file (path: generations/<model>/<task_id>.lean)")
    p.add_argument("--timeout", type=int, default=600)
    p.add_argument("--no-save", action="store_true", help="do not update verification_results.csv")

    p = sub.add_parser("generate", help="ask models to prove tasks and store their answers")
    p.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    tasks = p.add_mutually_exclusive_group(required=True)
    tasks.add_argument("--task", dest="task_ids", action="append", metavar="TASK_ID",
                       help="task to prove (repeatable)")
    tasks.add_argument("--all-tasks", action="store_true", help="every task in the dataset")
    models = p.add_mutually_exclusive_group()
    models.add_argument("--model", dest="models", action="append", metavar="MODEL",
                        help="model to query (repeatable); default: the model configured in .env")
    models.add_argument("--all-models", action="store_true",
                        help="every Open Math model used for the paper reviews")
    p.add_argument("--provider", choices=("openai", "anthropic"), default="openai")
    p.add_argument("--lean", action="store_true",
                   help="ask for a Lean proof of the formal statement instead of a written proof")
    p.add_argument("--force", action="store_true", help="regenerate proofs that already exist")
    p.add_argument("--jobs", type=int, default=8,
                   help="models queried in parallel (each model's tasks run in sequence; default 8)")

    p = sub.add_parser("render", help="rebuild the PDFs of stored written proofs")
    p.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    p.add_argument("--task", dest="task_id")
    p.add_argument("--model")

    p = sub.add_parser("judge", help="grade natural-language proofs with an LLM judge")
    p.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    p.add_argument("--task", dest="task_id")
    p.add_argument("--model", help="only proofs generated by this model (folder name)")
    p.add_argument("--file", type=Path, help="judge one file (path: generations/<model>/<task_id>.md)")
    p.add_argument("--provider", choices=("openai", "anthropic"), default="openai",
                   help="judge provider configured in .env (default: openai)")
    p.add_argument("--judge-model", help="override the provider's configured model")
    p.add_argument("--force", action="store_true", help="re-judge proofs that already have a judgment")

    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            records = load_dataset(args.dataset)
            ids = {r["id"] for r in records}
            formal = sorted(FORMAL_DIR.glob("*.lean")) if FORMAL_DIR.exists() else []
            for path in formal:
                if path.stem not in ids:
                    raise ValueError(f"{path}: no task with id {path.stem!r}")
                load_formal_statement(path.stem)
            print(f"Valid dataset: {len(records)} task(s), {len(formal)} formal statement(s).")
        elif args.command == "list":
            for record in load_dataset(args.dataset):
                lean = "lean" if (FORMAL_DIR / f"{record['id']}.lean").exists() else "-"
                print(f"{record['id']}\t{lean}\t{record.get('contributor', '')}".rstrip())
        elif args.command == "prompt":
            record = _find_task(load_dataset(args.dataset), args.task_id)
            formal = load_formal_statement(args.task_id) if args.lean else None
            print(build_prompt(record, formal))
        elif args.command == "judge":
            return _judge_command(args)
        elif args.command == "generate":
            return _generate_command(args)
        elif args.command == "render":
            return _render_command(args)
        else:
            if args.file:
                path = args.file.resolve()
                generations = [(path.parent.name, path.stem, path)]
            else:
                generations = discover_generations(task_id=args.task_id, model=args.model)
            if not generations:
                print(f"No generations found under {GENERATIONS_DIR.relative_to(REPOSITORY_ROOT)}/.")
                return 1
            results = verify_generations(generations, timeout=args.timeout)
            for r in results:
                line = f"{r.status:<22} {r.model:<24} {r.task_id}"
                if r.seconds:
                    line += f"  ({r.seconds:g}s)"
                print(line)
                if r.detail and not r.verified:
                    print(f"    {r.detail}")
            if not args.no_save:
                write_results(results)
                print(f"Saved to {RESULTS_FILE.relative_to(REPOSITORY_ROOT)}")
            lean_results = [r for r in results if r.status != "not_machine_checkable"]
            return 0 if all(r.verified for r in lean_results) else 1
    except (OSError, ValueError) as error:
        parser.exit(2, f"lemma-benchmark: error: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
