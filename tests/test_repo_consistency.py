"""Cross-file consistency checks for lists that are duplicated across the repo.

Each check guards a defect class that previously reached a pull request:

1. The checksummed-file list is duplicated in CHECKSUMS.sha256,
   scripts/bump-version.sh, hooks/pre-commit (array and help text) and
   .github/workflows/release.yml. A stale copy silently dropped files from
   integrity coverage.
2. scripts/remote-install.sh aborts when a file it verifies has no entry in
   CHECKSUMS.sha256, so every verified path must be listed.
3. The release workflow must stage every file it version-bumps or regenerates.
4. generator/validate.py checks each *_MARKERS set per platform and in a
   cross-platform loop; a set missing from the loop gave a false PASS.
5. Claude mode files must match core/mode-manifest.json, and every module a
   mode requires must exist.
6. The pre-implementation merge-conflict check must cover every unmerged
   state that `git status --porcelain` reports.
7. Gated fixes are withheld (never auto-applied) on non-interactive platforms,
   and withheld fixes are excluded from re-implementation and task reset.
8. The pipeline never reads a stale evaluation.md as the current result.

Run from the repository root: python3 tests/test_repo_consistency.py
"""

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "generator"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

SHELL_VAR = re.compile(r"\$\{[A-Za-z_]+\}")
PATH_CHARS = re.compile(r"^[A-Za-z0-9._/-]+$")


def read(rel_path):
    with open(os.path.join(ROOT, rel_path)) as f:
        return f.read()


def block_between(text, start, end, label):
    """Return the text between the first `start` and the next `end` after it."""
    i = text.find(start)
    if i == -1:
        raise AssertionError(f"{label}: start marker not found: {start!r}")
    j = text.find(end, i + len(start))
    if j == -1:
        raise AssertionError(f"{label}: end marker not found after start: {end!r}")
    return text[i + len(start):j]


def paths_in(block):
    """Extract repo-relative file/directory paths from a shell or YAML block."""
    found = []
    for line in block.splitlines():
        line = SHELL_VAR.sub("", line).replace("\\n", " ")
        for raw in line.split():
            token = raw.strip("\"'").rstrip("\\")
            if (not token or token == "CHECKSUMS.sha256" or token.startswith("-")
                    or not PATH_CHARS.match(token) or not ("/" in token or "." in token)
                    or token.strip(".") == ""):
                continue
            found.append(token)
    return found


def checksums_file_paths():
    paths = []
    for line in read("CHECKSUMS.sha256").splitlines():
        line = line.strip()
        if line:
            parts = line.split(None, 1)
            assert len(parts) == 2, f"Malformed CHECKSUMS.sha256 line: {line!r}"
            paths.append(parts[1].lstrip("*"))
    return paths


def bump_version_checksum_paths():
    text = read("scripts/bump-version.sh")
    return paths_in(block_between(text, "shasum -a 256 \\", "> CHECKSUMS.sha256", "bump-version.sh"))


def bump_version_versioned_files():
    text = read("scripts/bump-version.sh")
    return paths_in(block_between(text, "FILES=(", ")", "bump-version.sh FILES"))


def pre_commit_array_paths():
    text = read("hooks/pre-commit")
    return paths_in(block_between(text, "CHECKSUMMED_FILES=(", ")", "pre-commit array"))


def pre_commit_help_paths():
    text = read("hooks/pre-commit")
    block = block_between(text, "Regenerate checksums:", "Then:", "pre-commit help text")
    block = block.split("shasum -a 256", 1)[-1]
    return paths_in(block)


def release_checksum_paths():
    text = read(".github/workflows/release.yml")
    return paths_in(block_between(text, "shasum -a 256 \\", "> CHECKSUMS.sha256", "release.yml checksums"))


def release_staged_paths():
    text = read(".github/workflows/release.yml")
    return paths_in(block_between(text, "git add \\", "CHECKSUMS.sha256", "release.yml git add"))


def covered(path, staged):
    return any(path == s or (s.endswith("/") and path.startswith(s)) for s in staged)


def main():
    passed = 0
    failed = 0

    def check(ok, description, detail=""):
        nonlocal passed, failed
        if ok:
            passed += 1
            print(f"PASS: {description}")
        else:
            failed += 1
            print(f"FAIL: {description}" + (f"\n      {detail}" if detail else ""))

    # --- 1. Checksummed-file list is identical everywhere ---
    print("--- Checksummed file lists ---")
    canonical = checksums_file_paths()
    check(len(canonical) == len(set(canonical)), "CHECKSUMS.sha256 has no duplicate entries",
          f"duplicates: {sorted({p for p in canonical if canonical.count(p) > 1})}")
    for p in canonical:
        if not os.path.isfile(os.path.join(ROOT, p)):
            check(False, f"CHECKSUMS.sha256 entry exists on disk: {p}")
    sources = {
        "scripts/bump-version.sh --checksums": bump_version_checksum_paths(),
        "hooks/pre-commit CHECKSUMMED_FILES": pre_commit_array_paths(),
        "hooks/pre-commit help text": pre_commit_help_paths(),
        ".github/workflows/release.yml": release_checksum_paths(),
    }
    for name, paths in sources.items():
        missing = sorted(set(canonical) - set(paths))
        extra = sorted(set(paths) - set(canonical))
        check(not missing and not extra and len(paths) == len(set(paths)),
              f"{name} lists the same files as CHECKSUMS.sha256 ({len(canonical)})",
              f"missing={missing} extra={extra}")

    # --- 2. Every file remote-install verifies has a checksum entry ---
    print("\n--- Remote install verification coverage ---")
    verified = re.findall(r'verify_file\s+"[^"]*"\s+"([^"]+)"', read("scripts/remote-install.sh"))
    check(bool(verified), "remote-install.sh verify_file calls were found")
    for p in verified:
        check(p in canonical, f"remote-install verifies {p} and CHECKSUMS.sha256 lists it")

    # --- 3. Release workflow stages what it bumps and regenerates ---
    print("\n--- Release workflow staging ---")
    staged = release_staged_paths()
    must_stage = set(bump_version_versioned_files())
    must_stage |= {p for p in canonical if p.startswith(("platforms/", "skills/", ".claude-plugin/"))}
    for p in sorted(must_stage):
        check(covered(p, staged), f"release.yml stages {p}")

    # --- 4. validate.py marker parity ---
    print("\n--- Validator marker parity ---")
    validate_src = read("generator/validate.py")
    per_platform = set(re.findall(r"check_markers_present\(platform, content, (\w+_MARKERS)", validate_src))
    loop_lines = [ln for ln in validate_src.splitlines() if "for marker in WORKFLOW_MARKERS" in ln]
    check(len(loop_lines) == 1, "validate.py has exactly one cross-platform marker loop")
    loop = set(re.findall(r"\w+_MARKERS", loop_lines[0])) if loop_lines else set()
    check(per_platform == loop, f"cross-platform loop checks all {len(per_platform)} per-platform marker sets",
          f"only per-platform={sorted(per_platform - loop)} only loop={sorted(loop - per_platform)}")
    consistency_src = read("tests/test_platform_consistency.py")
    not_imported = sorted(m for m in per_platform if not re.search(rf"\b{m}\b", consistency_src))
    check(not not_imported, "tests/test_platform_consistency.py imports every marker set",
          f"not imported: {not_imported}")

    # --- 5. Claude modes match the manifest ---
    print("\n--- Mode manifest ---")
    manifest = json.loads(read("core/mode-manifest.json"))["modes"]
    expected_files = {f"{name}.md" for name in manifest}
    modes_dir = os.path.join(ROOT, "platforms", "claude", "modes")
    actual_files = {f for f in os.listdir(modes_dir) if f.endswith(".md")}
    check(actual_files == expected_files, "platforms/claude/modes/ matches core/mode-manifest.json",
          f"missing={sorted(expected_files - actual_files)} unexpected={sorted(actual_files - expected_files)}")
    from test_build import EXPECTED_CLAUDE_MODES  # noqa: E402
    check(set(EXPECTED_CLAUDE_MODES) == expected_files, "tests/test_build.py EXPECTED_CLAUDE_MODES matches the manifest",
          f"missing={sorted(expected_files - set(EXPECTED_CLAUDE_MODES))} extra={sorted(set(EXPECTED_CLAUDE_MODES) - expected_files)}")
    for mode, cfg in sorted(manifest.items()):
        absent = [m for m in cfg.get("modules", []) if not os.path.isfile(os.path.join(ROOT, "core", f"{m}.md"))]
        check(not absent, f"mode '{mode}' requires only existing core modules", f"absent: {absent}")

    # --- 6. Merge-conflict detection covers every unmerged state ---
    print("\n--- Merge-conflict detection ---")
    workflow = read("core/workflow.md")
    conflict_lines = [ln for ln in workflow.splitlines() if "merge conflicts detected" in ln.lower()]
    check(bool(conflict_lines), "core/workflow.md has a merge-conflict detection rule")
    for state in ("DD", "AU", "UD", "UA", "DU", "AA", "UU"):
        check(any(f"`{state}`" in ln for ln in conflict_lines), f"merge-conflict rule covers `{state}`")

    # --- 7. Gated fixes are withheld, not auto-applied, on non-interactive platforms ---
    print("\n--- Gated fix and headless fallback safety ---")
    stale_phrases = [
        "treat all `gated_fix` items as `auto_fix`",
        "treat `gated_fix` as `auto_fix`",
        "or auto-apply on non-interactive",
        "or auto-applied (non-interactive)",
        "gated_fix -> auto_fix",
        "also apply gated_fix items",
    ]
    scanned = ["core/evaluation.md", "core/pipeline.md", "core/dispatcher.md", "core/templates/evaluation.md"]
    scanned += [f".specops/action-routing/{n}.md" for n in ("requirements", "design", "tasks")]
    for rel in scanned:
        text = read(rel)
        found = [ph for ph in stale_phrases if ph in text]
        check(not found, f"{rel} does not describe auto-applying gated fixes", f"found: {found}")
    evaluation = read("core/evaluation.md")
    check("Withheld findings" in evaluation, "core/evaluation.md defines withheld findings")
    check("withheld finding" in evaluation.split("Implementation evaluation feedback (Phase 4B remediation)")[-1],
          "evaluation remediation step excludes withheld findings from task re-implementation")
    pipeline = read("core/pipeline.md")
    check("excluding any task whose purpose is a withheld finding" in pipeline,
          "pipeline task reset excludes withheld findings")
    check("every finding in remainingBlocking is withheld" in pipeline,
          "pipeline stops only when every remaining blocking finding is withheld")
    check("actionableCategories is empty" not in pipeline,
          "pipeline stop does not depend on failing dimension categories (persona-only failures continue)")
    check("blockingKey == previousBlockingKey" in pipeline,
          "pipeline zero-progress check compares blocking findings as well as scores")

    # --- 8. Pipeline never consumes a stale evaluation.md ---
    check("priorImplIterations" in pipeline, "pipeline records an evaluation.md freshness baseline before dispatch")
    check("NEVER read evaluation.md" in pipeline, "pipeline never reads evaluation.md after a failure/partial response")
    check("else if evaluationResponse is not valid JSON" in pipeline,
          "pipeline limits the markdown fallback to unparseable responses")

    print(f"\n{'=' * 40}")
    print(f"{passed} passed, {failed} failed out of {passed + failed} tests")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
