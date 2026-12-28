"""Build only the already-promoted LandPPT revision for the Oracle ARM64 host."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


APP_SERVICES = ("landppt-web", "landppt-web-2", "landppt-worker")
RENDERER = "landppt-pptx-renderer"
PRODUCTION = "refs/heads/deploy/production"
ORACLE = "refs/heads/deploy/oracle"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
REVISION = re.compile(r"[0-9a-f]{40}")


def run(*args, cwd=None):
    subprocess.run(args, cwd=cwd, check=True)


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def fetch(ref):
    tracking = ref.replace("refs/heads/", "refs/remotes/origin/")
    run("git", "fetch", "--no-tags", "origin", f"{ref}:{tracking}")
    return output("git", "rev-parse", tracking)


def services_at(revision):
    return json.loads(output("git", "show", f"{revision}:compose.yaml"))["services"]


def published_revision(image):
    run("docker", "pull", "--platform", "linux/amd64", image)
    revision = output("docker", "image", "inspect", "--format",
                      '{{index .Config.Labels "org.opencontainers.image.revision"}}', image)
    run("docker", "image", "rm", image)
    if not REVISION.fullmatch(revision):
        raise SystemExit("The promoted image has no valid source revision.")
    return revision


def resolve():
    production = fetch(PRODUCTION)
    oracle = fetch(ORACLE)
    source = services_at(production)
    app_revision = published_revision(source[APP_SERVICES[0]]["image"])
    renderer_revision = published_revision(source[RENDERER]["image"])
    if renderer_revision != app_revision:
        raise SystemExit("The production app and renderer refer to different source revisions.")
    config = json.loads(output("git", "show", f"{oracle}:compose.yaml"))
    needs_build = config.get("x-landppt-source") != app_revision
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as values:
        values.write(f"revision={app_revision}\nproduction={production}\n")
        values.write(f"build={'true' if needs_build else 'false'}\n")


def promote(production, revision, app, renderer):
    if not REVISION.fullmatch(production) or not REVISION.fullmatch(revision):
        raise SystemExit("Invalid source or deployment revision.")
    if not all(DIGEST.fullmatch(digest) for digest in (app, renderer)):
        raise SystemExit("Both published images must have immutable digests.")
    if output("git", "ls-remote", "--exit-code", "origin", PRODUCTION).split()[0] != production:
        raise SystemExit("Production advanced during the build; let the release for that promotion run.")
    repository = os.environ["GITHUB_REPOSITORY_OWNER"].lower()
    oracle = fetch(ORACLE)
    with tempfile.TemporaryDirectory() as scratch:
        worktree = Path(scratch) / "oracle"
        run("git", "worktree", "add", "--detach", str(worktree), oracle)
        try:
            path = worktree / "compose.yaml"
            config = json.loads(path.read_text())
            services = config["services"]
            images = [(service, "landppt", app) for service in APP_SERVICES]
            images.append((RENDERER, RENDERER, renderer))
            for name, image, digest in images:
                services[name]["image"] = f"ghcr.io/{repository}/{image}@{digest}"
                services[name]["pull_policy"] = "missing"
            config["x-landppt-source"] = revision
            path.write_text(json.dumps(config, indent=2) + "\n")
            run("git", "add", "compose.yaml", cwd=worktree)
            run("git", "-c", "user.name=github-actions[bot]", "-c",
                "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                "commit", "-m", f"chore(deploy): promote {revision} to Oracle ARM64", cwd=worktree)
            run("git", "push", "origin", f"HEAD:{ORACLE}", cwd=worktree)
        finally:
            run("git", "worktree", "remove", "--force", str(worktree))


if __name__ == "__main__":
    if sys.argv[1:] == ["resolve"]:
        resolve()
    elif len(sys.argv) == 6 and sys.argv[1] == "promote":
        promote(*sys.argv[2:])
    else:
        raise SystemExit("Expected resolve or promote PRODUCTION REVISION APP_DIGEST RENDERER_DIGEST.")
