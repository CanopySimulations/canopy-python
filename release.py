"""Release helpers for the canopy package.

Versions come from release tags, which look like v9.11. If the latest release tag is v9.10:
 - pull request builds are 9.11.dev<build ID>
 - master builds are 9.11rc<number of commits since v9.10>
 - the next release must be v9.11 or v10.0

Azure Pipelines runs the version command.
The GitHub release workflow runs the check-release command.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

RELEASE_TAG = re.compile(r'v([0-9]+)\.([0-9]+)')
MASTER = 'origin/master'
AZURE_PIPELINES_CHECK = 'CanopySimulations.canopy-python'

# A release version as (major, minor), for example (9, 11).
Version = tuple[int, int]


class ReleaseError(Exception):
    """A problem that stops a build or a release."""


# Versions

def git(*args: str) -> str:
    """Run a git command and return its output."""
    command = ['git', *args]
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    if result.returncode != 0:
        raise ReleaseError(f'{" ".join(command)} failed: {result.stderr.strip()}')
    return result.stdout.strip()


def parse_tag(tag: str) -> Version | None:
    """Return the version in a release tag, or None if it is not a release tag."""
    match = RELEASE_TAG.fullmatch(tag)
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def released_versions() -> list[Version]:
    """Return the versions of all release tags."""
    versions = []
    for tag in git('tag', '--list').splitlines():
        version = parse_tag(tag)
        if version is not None:
            versions.append(version)
    return versions


def latest_release() -> Version:
    """Return the highest released version, for example (9, 10) for v9.10."""
    versions = released_versions()
    if not versions:
        raise ReleaseError('No release tags found. Make sure the checkout includes tags.')
    return max(versions)


def next_minor(version: Version) -> Version:
    """Return the next minor version, for example (9, 11) after (9, 10)."""
    major, minor = version
    return major, minor + 1


def next_major(version: Version) -> Version:
    """Return the next major version, for example (10, 0) after (9, 10)."""
    major, _ = version
    return major + 1, 0


def as_text(version: Version) -> str:
    """Return a version as text, for example (9, 11) as '9.11'."""
    major, minor = version
    return f'{major}.{minor}'


def next_version() -> str:
    """Return the next minor version after the latest release, for example '9.11' after v9.10."""
    return as_text(next_minor(latest_release()))


def dev_version(build_id: int) -> str:
    """Return the version for a pull request build, for example '9.11.dev48213'."""
    return f'{next_version()}.dev{build_id}'


def rc_version() -> str:
    """Return the version for a master build, for example '9.11rc3' three commits after v9.10."""
    latest = latest_release()
    commits = git('rev-list', '--count', f'v{as_text(latest)}..HEAD')
    return f'{as_text(next_minor(latest))}rc{commits}'


# Release checks

def check_tag(tag: str) -> None:
    """Check that the tag is the next minor or major version after the latest release."""
    version = parse_tag(tag)
    if version is None:
        raise ReleaseError(f'{tag} is not a release tag. Release tags look like v9.11.')

    other_releases = [other for other in released_versions() if other != version]
    if other_releases:
        latest = max(other_releases)
        allowed = [next_minor(latest), next_major(latest)]
        if version not in allowed:
            raise ReleaseError(
                f'{tag} does not follow v{as_text(latest)}. '
                f'Use v{as_text(allowed[0])} or v{as_text(allowed[1])}.')


def check_on_master(commit: str) -> None:
    """Check that the commit is on master."""
    result = subprocess.run(['git', 'merge-base', '--is-ancestor', commit, MASTER], check=False)
    if result.returncode != 0:
        raise ReleaseError(f'Commit {commit} is not on master.')


def check_azure_pipelines_passed(repository: str, commit: str) -> None:
    """Check that the latest Azure Pipelines build of the commit passed, as reported to GitHub."""
    token = os.environ.get('GITHUB_TOKEN')
    if not token:
        raise ReleaseError('Set GITHUB_TOKEN so the Azure Pipelines result can be read from GitHub.')

    url = (f'https://api.github.com/repos/{repository}/commits/{commit}/check-runs'
           f'?check_name={AZURE_PIPELINES_CHECK}')
    check_runs = get_json(url, token)['check_runs']
    if not check_runs:
        raise ReleaseError(
            'There is no Azure Pipelines build of this commit yet. Re-run this job when it has passed.')

    latest = max(check_runs, key=lambda check_run: check_run['id'])
    if latest['status'] != 'completed':
        raise ReleaseError(
            'The Azure Pipelines build of this commit has not finished. Re-run this job when it has passed.')

    conclusion = latest['conclusion']
    if conclusion != 'success':
        raise ReleaseError(
            f'The Azure Pipelines build of this commit finished with "{conclusion}". See {latest["html_url"]}')


def check_release(repository: str, tag: str | None, commit: str | None) -> None:
    """Run every check that must pass before a release is published to PyPI.

    Without a tag and commit this is a dry run: it checks a release of the next version
    from the latest master commit.
    """
    if tag is None:
        tag = f'v{next_version()}'
    if commit is None:
        commit = git('rev-parse', MASTER)
    print(f'Checking release {tag} of commit {commit}')

    check_tag(tag)
    print('Tag follows the latest release: OK')

    check_on_master(commit)
    print('Commit is on master: OK')

    check_azure_pipelines_passed(repository, commit)
    print('Azure Pipelines build passed: OK')


# HTTP

def get_json(url: str, token: str) -> dict:
    """Send an authorised GET request and return the JSON response."""
    request = urllib.request.Request(url, headers={'Authorization': f'Bearer {token}'})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def main() -> int:
    """Run the command given on the command line and return the exit code."""
    parser = argparse.ArgumentParser(description='Release helpers for the canopy package.')
    commands = parser.add_subparsers(dest='command', required=True)

    version_parser = commands.add_parser('version', help='Print the version for a build.')
    build_type = version_parser.add_mutually_exclusive_group()
    build_type.add_argument('--dev', type=int, metavar='BUILD_ID',
                            help='Pull request build, for example 9.11.dev48213.')
    build_type.add_argument('--rc', action='store_true',
                            help='Master build, for example 9.11rc3.')

    check_parser = commands.add_parser('check-release', help='Check a release before it is published to PyPI.')
    check_parser.add_argument('--repository', required=True,
                              help='GitHub repository, for example CanopySimulations/canopy-python.')
    check_parser.add_argument('--tag', help='Release tag. Defaults to the next version.')
    check_parser.add_argument('--commit',
                              help='Commit the release tag points to. Defaults to the latest master commit.')

    args = parser.parse_args()
    try:
        if args.command == 'version':
            if args.dev is not None:
                print(dev_version(args.dev))
            elif args.rc:
                print(rc_version())
            else:
                print(next_version())
        else:
            check_release(args.repository, args.tag, args.commit)
    except (ReleaseError, urllib.error.URLError, TimeoutError) as error:
        print(f'Error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
