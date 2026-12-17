# Publish a reviewed release

1. Follow the [release checklist](https://github.com/tempmail-here/tempmail-api/blob/main/MAINTENANCE.md). Verify the tagged distributions in a clean environment before publishing the GitHub release.
2. Protect the GitHub environment `pypi` with a reviewer and restrict deployments to main. Configure the PyPI trusted publisher for project `tempmail-here`, owner `tempmail-here`, repository `tempmail-python`, workflow `publish.yml`, environment `pypi`. Use a pending publisher for the first release. Never add a PyPI token to GitHub.
3. Update the tag, exact filenames and independently reviewed SHA-256 values in `.github/workflows/publish.yml`. Review that change as release code. A push to main verifies the public assets without publishing.
4. After approval and successful checks, dispatch the workflow on main with the exact tag. Review the run before approving deployment. Only the publish job can request an OIDC token.
5. Check PyPI files, hashes and attestations. Install the exact version in a clean environment and run the client tests. If a run fails, inspect PyPI before retrying. Never replace an existing release.
