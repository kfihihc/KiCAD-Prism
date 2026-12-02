"""Unit tests for GitHub/GitLab/Forgejo Release publishing."""

from __future__ import annotations

import io
import json
import os
import sys
import tarfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:  # pragma: no cover - import bootstrap
    sys.path.insert(0, str(REPO_ROOT))

from app.services import forge_publish_service as forge  # noqa: E402


def _dossier_tar(*names: str, mtime: int = 0) -> bytes:
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w:gz") as archive:
        for name in names:
            data = f"{name}\n".encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = mtime
            archive.addfile(info, io.BytesIO(data))
    return payload.getvalue()


class _Response:
    def __init__(self, status_code: int, payload: dict | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text
        self.reason = "error"
        self.content = b"{}" if payload is not None else b""

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class ForgeDescribeTests(unittest.TestCase):
    def test_github_remote_is_detected(self) -> None:
        with patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"):
            target = forge.describe_forge("https://github.com/org/board.git")
        self.assertEqual(target.kind, "github")
        self.assertEqual(target.owner_repo, "org/board")
        self.assertTrue(target.token_configured)

    def test_gitlab_remote_is_detected(self) -> None:
        with patch.object(forge.settings, "GITLAB_TOKEN", ""):
            target = forge.describe_forge("https://gitlab.com/group/board.git")
        self.assertEqual(target.kind, "gitlab")
        self.assertFalse(target.token_configured)
        self.assertIn("GITLAB_TOKEN", target.token_hint)

    def test_unsupported_host_explains_the_limit(self) -> None:
        target = forge.describe_forge("https://bitbucket.org/org/board.git")
        self.assertEqual(target.kind, "unsupported")
        self.assertIn("GitHub, GitLab, and Forgejo", target.token_hint)

    def test_a_hostname_that_contains_gitlab_or_forgejo_is_not_auto_enabled(self) -> None:
        with patch.object(forge.settings, "PRISM_FORGE_HOSTS", ""):
            gl_target = forge.describe_forge("https://notgitlab.example.com/org/board.git")
            fj_target = forge.describe_forge("https://notforgejo.example.com/org/board.git")
        self.assertEqual(gl_target.kind, "unsupported")
        self.assertEqual(fj_target.kind, "unsupported")

    def test_configured_self_hosted_forgejo_resolves(self) -> None:
        with (
            patch.object(forge.settings, "PRISM_FORGE_HOSTS", "git.acme.test=forgejo"),
            patch.object(forge.settings, "FORGEJO_TOKEN", ""),
        ):
            missing = forge.describe_forge("https://git.acme.test/org/board.git")
        self.assertEqual(missing.kind, "forgejo")
        self.assertEqual(missing.name, "Forgejo")
        self.assertEqual(missing.api_root, "https://git.acme.test/api/v1")
        self.assertFalse(missing.token_configured)
        self.assertIn("FORGEJO_TOKEN", missing.token_hint)
        self.assertIn("write:repository", missing.token_hint)

        with (
            patch.object(forge.settings, "PRISM_FORGE_HOSTS", "git.acme.test=forgejo"),
            patch.object(forge.settings, "FORGEJO_TOKEN", "fjpat-example"),
        ):
            ready = forge.describe_forge("https://git.acme.test/org/board.git")
        self.assertTrue(ready.token_configured)
        self.assertNotIn("fjpat-example", repr(ready))
        self.assertNotIn("fjpat-example", str(ready.to_dict()))

    def test_configured_self_hosted_gitlab_resolves(self) -> None:
        with (
            patch.object(forge.settings, "PRISM_FORGE_HOSTS", "git.acme.test=gitlab"),
            patch.object(forge.settings, "GITLAB_TOKEN", "glpat-example"),
        ):
            target = forge.describe_forge("https://git.acme.test/group/board.git")
        self.assertEqual(target.kind, "gitlab")
        self.assertEqual(target.api_root, "https://git.acme.test/api/v4")
        self.assertTrue(target.token_configured)

    def test_structured_self_hosted_targets_use_their_own_token_references(self) -> None:
        config = json.dumps(
            [
                {
                    "host": "git-a.acme.test",
                    "kind": "gitlab",
                    "api_root": "https://gateway.acme.test/one/api/v4",
                    "token_name": "ACME_A_TOKEN",
                },
                {
                    "host": "git-b.acme.test",
                    "kind": "gitlab",
                    "api_root": "https://gateway.acme.test/two/api/v4",
                    "token_name": "ACME_B_TOKEN",
                },
            ]
        )
        with (
            patch.object(forge.settings, "PRISM_FORGE_HOSTS", config),
            patch.dict(os.environ, {"ACME_A_TOKEN": "token-a", "ACME_B_TOKEN": "token-b"}, clear=False),
        ):
            first = forge.describe_forge("https://git-a.acme.test/group/board.git")
            second = forge.describe_forge("https://git-b.acme.test/group/board.git")
        self.assertTrue(first.token_configured)
        self.assertTrue(second.token_configured)
        self.assertNotIn("token-a", repr(first))
        self.assertNotIn("token-b", repr(second))
        self.assertNotIn("token-a", str(first.to_dict()))
        self.assertNotIn("token-b", str(second.to_dict()))


class ForgeZipTests(unittest.TestCase):
    def test_dossier_tar_is_repacked_as_zip(self) -> None:
        zip_bytes = forge.dossier_tar_to_zip(_dossier_tar("manifest.json", "docs/cover.pdf"))
        import zipfile

        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            self.assertEqual(set(archive.namelist()), {"manifest.json", "docs/cover.pdf"})

    def test_dossier_zip_carries_the_tar_mtime(self) -> None:
        from datetime import datetime, timezone
        import zipfile

        stamp = int(datetime(2026, 8, 14, 3, 39, tzinfo=timezone.utc).timestamp())
        zip_bytes = forge.dossier_tar_to_zip(_dossier_tar("manifest.json", mtime=stamp))
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            self.assertEqual(archive.getinfo("manifest.json").date_time, (2026, 8, 14, 3, 39, 0))

    def test_filename_is_safe(self) -> None:
        self.assertEqual(forge.release_zip_filename("USB PD", "v1.0.0"), "USB-PD-v1.0.0.zip")


class ForgePublishTests(unittest.TestCase):
    def test_missing_github_token_is_actionable(self) -> None:
        with patch.object(forge.settings, "GITHUB_TOKEN", ""):
            with self.assertRaises(forge.ForgePublishError) as caught:
                forge.publish_release(
                    repo_url="https://github.com/org/board.git",
                    commit_sha="a" * 40,
                    tag="v1.0.0",
                    title="",
                    notes="",
                    zip_bytes=b"zip",
                    filename="board-v1.0.0.zip",
                )
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn("GITHUB_TOKEN", str(caught.exception))

    def test_github_creates_a_release_and_uploads_the_zip(self) -> None:
        calls: list[dict] = []

        def request(method, url, **kwargs):  # noqa: ANN001
            calls.append({"method": method, "url": url, "json": kwargs.get("json"), "data": kwargs.get("data")})
            if method == "POST" and url.endswith("/releases"):
                return _Response(
                    201,
                    {
                        "html_url": "https://github.com/org/board/releases/tag/v1.0.0",
                        "upload_url": "https://uploads.github.com/repos/org/board/releases/1/assets{?name,label}",
                    },
                )
            return _Response(201, {})

        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            published = forge.publish_release(
                repo_url="https://github.com/org/board.git",
                commit_sha="a" * 40,
                tag="v1.0.0",
                title="Board",
                notes="notes",
                zip_bytes=b"zip-bytes",
                filename="board-v1.0.0.zip",
            )
        self.assertEqual(published["url"], "https://github.com/org/board/releases/tag/v1.0.0")
        self.assertEqual(calls[0]["json"]["tag_name"], "v1.0.0")
        self.assertEqual(calls[0]["json"]["name"], "v1.0.0")
        self.assertEqual(calls[0]["json"]["target_commitish"], "a" * 40)
        self.assertIn("name=board-v1.0.0.zip", calls[1]["url"])
        self.assertEqual(calls[1]["data"], b"zip-bytes")

    def test_failed_asset_upload_removes_the_release_it_created(self) -> None:
        """An assetless Release is unretryable: its tag blocks the next create."""

        calls: list[tuple[str, str]] = []

        def request(method, url, **_kwargs):  # noqa: ANN001
            calls.append((method, url))
            if method == "POST" and url.endswith("/releases"):
                return _Response(
                    201,
                    {
                        "id": 4242,
                        "html_url": "https://github.com/org/board/releases/tag/v1.0.0",
                        "upload_url": "https://uploads.github.com/repos/org/board/releases/4242/assets{?name,label}",
                    },
                )
            if "uploads.github.com" in url:
                return _Response(502, {"message": "upstream timeout"})
            return _Response(204, {})

        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            with self.assertRaises(forge.ForgePublishError) as caught:
                forge.publish_release(
                    repo_url="https://github.com/org/board.git",
                    commit_sha="a" * 40,
                    tag="v1.0.0",
                    title="Board",
                    notes="notes",
                    zip_bytes=b"zip-bytes",
                    filename="board-v1.0.0.zip",
                )
        self.assertIn("removed", str(caught.exception))
        self.assertIn(
            ("DELETE", "https://api.github.com/repos/org/board/releases/4242"), calls
        )
        # The tag stays unless the caller says the publish created it.
        self.assertNotIn(
            ("DELETE", "https://api.github.com/repos/org/board/git/refs/tags/v1.0.0"), calls
        )

    def test_failed_asset_upload_deletes_a_tag_the_publish_created(self) -> None:
        """D32: GitHub creates the tag with the Release; a rollback takes both down."""

        calls: list[tuple[str, str]] = []

        def request(method, url, **_kwargs):  # noqa: ANN001
            calls.append((method, url))
            if method == "POST" and url.endswith("/releases"):
                return _Response(
                    201,
                    {
                        "id": 4242,
                        "upload_url": "https://uploads.github.com/repos/org/board/releases/4242/assets{?name,label}",
                    },
                )
            if "uploads.github.com" in url:
                return _Response(502, {"message": "upstream timeout"})
            return _Response(204, {})

        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            with self.assertRaises(forge.ForgePublishError):
                forge.publish_release(
                    repo_url="https://github.com/org/board.git",
                    commit_sha="a" * 40,
                    tag="v1.0.0",
                    title="Board",
                    notes="notes",
                    zip_bytes=b"zip-bytes",
                    filename="board-v1.0.0.zip",
                    new_tag=True,
                )
        self.assertEqual(
            calls[-2:],
            [
                ("DELETE", "https://api.github.com/repos/org/board/releases/4242"),
                ("DELETE", "https://api.github.com/repos/org/board/git/refs/tags/v1.0.0"),
            ],
        )

    def test_github_uploads_extra_assets_and_rolls_them_back_together(self) -> None:
        calls: list[tuple[str, str]] = []

        def request(method, url, **_kwargs):  # noqa: ANN001
            calls.append((method, url))
            if method == "POST" and url.endswith("/releases"):
                return _Response(
                    201,
                    {
                        "id": 7,
                        "html_url": "https://github.com/org/board/releases/tag/v1.0.0",
                        "upload_url": "https://uploads.github.com/repos/org/board/releases/7/assets{?name,label}",
                    },
                )
            if "jlcpcb-upload.zip" in url:
                return _Response(502, {"message": "pack failed"})
            return _Response(201, {})

        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            with self.assertRaises(forge.ForgePublishError):
                forge.publish_release(
                    repo_url="https://github.com/org/board.git",
                    commit_sha="a" * 40,
                    tag="v1.0.0",
                    title="ignored",
                    notes="",
                    zip_bytes=b"zip-bytes",
                    filename="board-v1.0.0.zip",
                    extra_assets=[("board-v1.0.0-jlcpcb-upload.zip", b"pack")],
                )
        self.assertIn(("DELETE", "https://api.github.com/repos/org/board/releases/7"), calls)

    def test_gitlab_uploads_a_package_then_creates_the_release(self) -> None:
        calls: list[str] = []

        def request(method, url, **kwargs):  # noqa: ANN001
            calls.append(f"{method} {url}")
            return _Response(201, {})

        with (
            patch.object(forge.settings, "GITLAB_TOKEN", "glpat-example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            published = forge.publish_release(
                repo_url="https://gitlab.com/group/board.git",
                commit_sha="b" * 40,
                tag="v2.0.0",
                title="Board",
                notes="",
                zip_bytes=b"zip-bytes",
                filename="board-v2.0.0.zip",
            )
        self.assertEqual(published["forge"], "gitlab")
        self.assertIn("/-/releases/v2.0.0", published["url"])
        self.assertTrue(calls[0].startswith("PUT "))
        self.assertTrue(calls[1].startswith("POST "))
        self.assertIn("/packages/generic/", calls[0])
        self.assertTrue(calls[1].endswith("/releases"))

    def test_self_hosted_gitlab_publish_uses_api_prefix_and_per_host_header(self) -> None:
        config = json.dumps(
            [
                {
                    "host": "git-a.acme.test",
                    "kind": "gitlab",
                    "api_root": "https://gateway.acme.test/one/api/v4",
                    "token_name": "ACME_A_TOKEN",
                },
                {
                    "host": "git-b.acme.test",
                    "kind": "gitlab",
                    "api_root": "https://gateway.acme.test/two/api/v4",
                    "token_name": "ACME_B_TOKEN",
                },
            ]
        )
        calls: list[dict] = []

        def request(method, url, **kwargs):  # noqa: ANN001
            calls.append({"method": method, "url": url, "headers": kwargs["headers"]})
            return _Response(201, {})

        with (
            patch.object(forge.settings, "PRISM_FORGE_HOSTS", config),
            patch.dict(os.environ, {"ACME_A_TOKEN": "token-a", "ACME_B_TOKEN": "token-b"}, clear=False),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            forge.publish_release(
                repo_url="https://git-a.acme.test/group/board.git",
                commit_sha="a" * 40,
                tag="v1.0.0",
                title="Board",
                notes="",
                zip_bytes=b"zip-a",
                filename="board-a.zip",
            )
            forge.publish_release(
                repo_url="https://git-b.acme.test/group/board.git",
                commit_sha="b" * 40,
                tag="v2.0.0",
                title="Board",
                notes="",
                zip_bytes=b"zip-b",
                filename="board-b.zip",
            )
        self.assertEqual(calls[0]["url"], "https://gateway.acme.test/one/api/v4/projects/group%2Fboard/packages/generic/v1.0.0/v1.0.0/board-a.zip")
        self.assertEqual(calls[0]["headers"]["PRIVATE-TOKEN"], "token-a")
        self.assertEqual(calls[1]["url"], "https://gateway.acme.test/one/api/v4/projects/group%2Fboard/releases")
        self.assertEqual(calls[1]["headers"]["PRIVATE-TOKEN"], "token-a")
        self.assertEqual(calls[2]["url"], "https://gateway.acme.test/two/api/v4/projects/group%2Fboard/packages/generic/v2.0.0/v2.0.0/board-b.zip")
        self.assertEqual(calls[2]["headers"]["PRIVATE-TOKEN"], "token-b")
        self.assertEqual(calls[3]["headers"]["PRIVATE-TOKEN"], "token-b")

    def test_clone_only_token_is_reported_as_forbidden(self) -> None:
        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_clone"),
            patch.object(
                forge.requests,
                "request",
                return_value=_Response(403, {"message": "Resource not accessible by integration"}),
            ),
        ):
            with self.assertRaises(forge.ForgePublishError) as caught:
                forge.publish_release(
                    repo_url="https://github.com/org/board.git",
                    commit_sha="a" * 40,
                    tag="v1.0.0",
                    title="",
                    notes="",
                    zip_bytes=b"zip",
                    filename="board-v1.0.0.zip",
                )
        self.assertEqual(caught.exception.status_code, 403)
        self.assertIn("contents:write", str(caught.exception))

    def test_invalid_tag_is_rejected_before_calling_the_forge(self) -> None:
        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request") as request,
        ):
            with self.assertRaises(forge.ForgePublishError):
                forge.publish_release(
                    repo_url="https://github.com/org/board.git",
                    commit_sha="a" * 40,
                    tag="refs/tags/v1",
                    title="",
                    notes="",
                    zip_bytes=b"zip",
                    filename="board.zip",
                )
        request.assert_not_called()

    def test_requests_never_follow_redirects_with_forge_credentials(self) -> None:
        with (
            patch.object(forge.settings, "GITLAB_TOKEN", "glpat-example"),
            patch.object(
                forge.requests,
                "request",
                return_value=_Response(302, {}, text="redirect"),
            ) as request,
        ):
            with self.assertRaisesRegex(forge.ForgePublishError, "unexpected redirect"):
                forge.publish_release(
                    repo_url="https://gitlab.com/group/board.git",
                    commit_sha="a" * 40,
                    tag="v1.0.0",
                    title="",
                    notes="",
                    zip_bytes=b"zip",
                    filename="board.zip",
                )
        self.assertFalse(request.call_args.kwargs["allow_redirects"])

    def test_error_detail_redacts_before_truncating_the_response(self) -> None:
        detail = forge._error_detail(
            _Response(500, None, text=("x" * 299) + "secret-token-tail"),
            sensitive_values=("secret-token-tail",),
        )
        self.assertNotIn("secret-token-tail", detail)

    def test_error_detail_redacts_bare_bearer_and_token_credentials(self) -> None:
        bearer_detail = forge._error_detail(
            _Response(500, None, text="upstream echoed ghp-secret"),
            sensitive_values=forge._sensitive_header_values(
                {"Authorization": "Bearer ghp-secret"}
            ),
        )
        self.assertNotIn("ghp-secret", bearer_detail)
        token_detail = forge._error_detail(
            _Response(500, None, text="upstream echoed fjpat-secret"),
            sensitive_values=forge._sensitive_header_values(
                {"Authorization": "token fjpat-secret"}
            ),
        )
        self.assertNotIn("fjpat-secret", token_detail)

    def test_forgejo_creates_a_release_and_uploads_multipart_assets(self) -> None:
        calls: list[dict] = []

        def request(method, url, **kwargs):  # noqa: ANN001
            calls.append(
                {
                    "method": method,
                    "url": url,
                    "headers": kwargs.get("headers"),
                    "json": kwargs.get("json"),
                    "params": kwargs.get("params"),
                    "files": kwargs.get("files"),
                }
            )
            if method == "POST" and url.endswith("/releases"):
                return _Response(
                    201,
                    {
                        "id": 91,
                        "html_url": "https://git.acme.test/org/board/releases/tag/v1.2.0",
                    },
                )
            return _Response(201, {"id": 501})

        with (
            patch.object(forge.settings, "PRISM_FORGE_HOSTS", "git.acme.test=forgejo"),
            patch.object(forge.settings, "FORGEJO_TOKEN", "fjpat-example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            published = forge.publish_release(
                repo_url="https://git.acme.test/org/board.git",
                commit_sha="c" * 40,
                tag="v1.2.0",
                title="Ignored Title",
                notes="Forgejo notes",
                zip_bytes=b"zip-bytes",
                filename="board-v1.2.0.zip",
                extra_assets=[("board-v1.2.0-jlcpcb-upload.zip", b"pack-bytes")],
            )
        self.assertEqual(published, {
            "url": "https://git.acme.test/org/board/releases/tag/v1.2.0",
            "tag": "v1.2.0",
            "forge": "forgejo",
        })
        self.assertEqual(calls[0]["method"], "POST")
        self.assertEqual(calls[0]["url"], "https://git.acme.test/api/v1/repos/org/board/releases")
        self.assertEqual(calls[0]["headers"]["Authorization"], "token fjpat-example")
        self.assertEqual(calls[0]["json"]["tag_name"], "v1.2.0")
        self.assertEqual(calls[0]["json"]["name"], "v1.2.0")
        self.assertEqual(calls[0]["json"]["target_commitish"], "c" * 40)
        self.assertEqual(calls[0]["json"]["body"], "Forgejo notes")
        self.assertEqual(calls[1]["url"], "https://git.acme.test/api/v1/repos/org/board/releases/91/assets")
        self.assertEqual(calls[1]["params"], {"name": "board-v1.2.0.zip"})
        self.assertEqual(calls[1]["files"]["attachment"], ("board-v1.2.0.zip", b"zip-bytes", "application/zip"))
        self.assertEqual(calls[2]["params"], {"name": "board-v1.2.0-jlcpcb-upload.zip"})
        self.assertEqual(
            calls[2]["files"]["attachment"],
            ("board-v1.2.0-jlcpcb-upload.zip", b"pack-bytes", "application/zip"),
        )

    def test_forgejo_failed_asset_upload_removes_release_and_only_new_tag(self) -> None:
        for new_tag in (False, True):
            calls: list[tuple[str, str]] = []

            def request(method, url, **_kwargs):  # noqa: ANN001
                calls.append((method, url))
                if method == "POST" and url.endswith("/releases"):
                    return _Response(201, {"id": 77})
                if method == "POST" and "/assets" in url:
                    return _Response(502, {"message": "storage failed"})
                return _Response(204, {})

            with (
                patch.object(forge.settings, "PRISM_FORGE_HOSTS", "git.acme.test=forgejo"),
                patch.object(forge.settings, "FORGEJO_TOKEN", "fjpat-example"),
                patch.object(forge.requests, "request", side_effect=request),
            ):
                with self.assertRaises(forge.ForgePublishError) as caught:
                    forge.publish_release(
                        repo_url="https://git.acme.test/org/board.git",
                        commit_sha="c" * 40,
                        tag="v1.2.0",
                        title="Board",
                        notes="",
                        zip_bytes=b"zip-bytes",
                        filename="board-v1.2.0.zip",
                        new_tag=new_tag,
                    )
            self.assertIn("incomplete Forgejo Release was removed", str(caught.exception))
            self.assertIn(("DELETE", "https://git.acme.test/api/v1/repos/org/board/releases/77"), calls)
            tag_delete = ("DELETE", "https://git.acme.test/api/v1/repos/org/board/tags/v1.2.0")
            if new_tag:
                self.assertIn(tag_delete, calls)
            else:
                self.assertNotIn(tag_delete, calls)

    def test_forgejo_structured_host_uses_api_prefix_and_custom_token(self) -> None:
        config = json.dumps(
            [
                {
                    "host": "git.acme.test",
                    "kind": "forgejo",
                    "api_root": "https://gateway.acme.test/fj/api/v1",
                    "token_name": "ACME_FJ_TOKEN",
                }
            ]
        )
        calls: list[dict] = []

        def request(method, url, **kwargs):  # noqa: ANN001
            calls.append({"method": method, "url": url, "headers": kwargs["headers"]})
            if method == "POST" and url.endswith("/releases"):
                return _Response(201, {"id": 12})
            return _Response(201, {})

        with (
            patch.object(forge.settings, "PRISM_FORGE_HOSTS", config),
            patch.dict(os.environ, {"ACME_FJ_TOKEN": "fj-custom"}, clear=False),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            published = forge.publish_release(
                repo_url="https://git.acme.test/org/board.git",
                commit_sha="d" * 40,
                tag="v3.0.0",
                title="Board",
                notes="",
                zip_bytes=b"zip-fj",
                filename="board-v3.0.0.zip",
            )
        self.assertEqual(published["url"], "https://git.acme.test/org/board/releases/tag/v3.0.0")
        self.assertEqual(calls[0]["url"], "https://gateway.acme.test/fj/api/v1/repos/org/board/releases")
        self.assertEqual(calls[0]["headers"]["Authorization"], "token fj-custom")
        self.assertEqual(calls[1]["url"], "https://gateway.acme.test/fj/api/v1/repos/org/board/releases/12/assets")

    def test_forgejo_refused_token_names_write_repository_scope(self) -> None:
        with (
            patch.object(forge.settings, "PRISM_FORGE_HOSTS", "git.acme.test=forgejo"),
            patch.object(forge.settings, "FORGEJO_TOKEN", "fj-readonly"),
            patch.object(
                forge.requests,
                "request",
                return_value=_Response(403, {"message": "token lacks repository write scope"}),
            ),
        ):
            with self.assertRaises(forge.ForgePublishError) as caught:
                forge.publish_release(
                    repo_url="https://git.acme.test/org/board.git",
                    commit_sha="a" * 40,
                    tag="v1.0.0",
                    title="",
                    notes="",
                    zip_bytes=b"zip",
                    filename="board-v1.0.0.zip",
                )
        self.assertEqual(caught.exception.status_code, 403)
        self.assertIn("write:repository", str(caught.exception))


class ForgeListTests(unittest.TestCase):
    def test_github_releases_are_normalized(self) -> None:
        def request(method, url, **kwargs):  # noqa: ANN001
            self.assertEqual(method, "GET")
            return _Response(
                200,
                [
                    {
                        "tag_name": "v1.0.0",
                        "published_at": "2026-01-02T00:00:00Z",
                        "target_commitish": "a" * 40,
                        "body": "First line\nSecond",
                    }
                ],
            )

        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            rows = forge.list_releases("https://github.com/org/board.git")
        self.assertEqual(rows[0]["tag"], "v1.0.0")
        self.assertEqual(rows[0]["commit_hash"], "a" * 40)
        self.assertEqual(rows[0]["message"], "First line")

    def test_list_releases_degrades_when_the_token_is_missing(self) -> None:
        with patch.object(forge.settings, "GITHUB_TOKEN", ""):
            self.assertEqual(forge.list_releases("https://github.com/org/board.git"), [])

    def test_tag_exists_on_github(self) -> None:
        calls: list[str] = []

        def request(method, url, **_kwargs):  # noqa: ANN001
            calls.append(url)
            return _Response(200, {"ref": "refs/tags/v1.0.0"})

        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            self.assertTrue(forge.tag_exists("https://github.com/org/board.git", "v1.0.0"))
        # A tag pushed without a Release still takes the name, so the question
        # has to be asked of the Git ref rather than of the Releases list.
        self.assertIn("/git/ref/tags/v1.0.0", calls[0])

    def test_a_tag_without_a_release_still_reads_as_taken(self) -> None:
        def request(method, url, **_kwargs):  # noqa: ANN001
            if "/git/ref/tags/" in url:
                return _Response(200, {"ref": "refs/tags/v2.0.0"})
            return _Response(404, {"message": "Not Found"})

        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            self.assertTrue(forge.tag_exists("https://github.com/org/board.git", "v2.0.0"))

    def test_gitlab_tag_existence_asks_the_repository_tags(self) -> None:
        calls: list[str] = []

        def request(method, url, **_kwargs):  # noqa: ANN001
            calls.append(url)
            return _Response(200, {"name": "v1.0.0"})

        with (
            patch.object(forge.settings, "GITLAB_TOKEN", "glpat_example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            self.assertTrue(forge.tag_exists("https://gitlab.com/org/board.git", "v1.0.0"))
        self.assertIn("/repository/tags/v1.0.0", calls[0])

    def test_forgejo_releases_and_tag_existence(self) -> None:
        calls: list[tuple[str, str, dict | None]] = []

        def request(method, url, **kwargs):  # noqa: ANN001
            calls.append((method, url, kwargs.get("params")))
            if url.endswith("/releases"):
                return _Response(
                    200,
                    [
                        {
                            "tag_name": "v1.0.0",
                            "published_at": "2026-02-03T00:00:00Z",
                            "target_commitish": "e" * 40,
                            "body": "Initial release\nDetails",
                            "html_url": "https://git.acme.test/org/board/releases/tag/v1.0.0",
                        }
                    ],
                )
            if "/tags/v1.0.0" in url:
                return _Response(200, {"name": "v1.0.0"})
            return _Response(404, {"message": "Not Found"})

        with (
            patch.object(forge.settings, "PRISM_FORGE_HOSTS", "git.acme.test=forgejo"),
            patch.object(forge.settings, "FORGEJO_TOKEN", "fjpat-example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            rows = forge.list_releases("https://git.acme.test/org/board.git", limit=5)
            exists = forge.tag_exists("https://git.acme.test/org/board.git", "v1.0.0")
            absent = forge.tag_exists("https://git.acme.test/org/board.git", "v9.9.9")
        self.assertEqual(rows, [
            {
                "tag": "v1.0.0",
                "date": "2026-02-03T00:00:00Z",
                "commit_hash": "e" * 40,
                "message": "Initial release",
                "url": "https://git.acme.test/org/board/releases/tag/v1.0.0",
            }
        ])
        self.assertEqual(calls[0], ("GET", "https://git.acme.test/api/v1/repos/org/board/releases", {"limit": 5, "page": 1}))
        self.assertTrue(exists)
        self.assertFalse(absent)
        self.assertEqual(calls[1][1], "https://git.acme.test/api/v1/repos/org/board/tags/v1.0.0")

    def test_missing_tag_is_not_an_error(self) -> None:
        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", return_value=_Response(404, {"message": "Not Found"})),
        ):
            self.assertFalse(forge.tag_exists("https://github.com/org/board.git", "v9.9.9"))

    def test_list_releases_is_empty_when_the_forge_fails(self) -> None:
        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", return_value=_Response(502, {"message": "bad gateway"})),
        ):
            self.assertEqual(forge.list_releases("https://github.com/org/board.git"), [])


class ForgeAdapterTests(unittest.TestCase):
    """``forge_for`` hands back one adapter per forge; ``remove_release`` undoes a create."""

    def test_forge_for_refuses_without_a_token_and_names_it(self) -> None:
        with patch.object(forge.settings, "GITHUB_TOKEN", ""):
            with self.assertRaises(forge.ForgePublishError) as caught:
                forge.forge_for("https://github.com/org/board.git")
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn("GITHUB_TOKEN", str(caught.exception))

    def test_forge_for_picks_the_adapter_by_host(self) -> None:
        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.settings, "GITLAB_TOKEN", "glpat-example"),
            patch.object(forge.settings, "PRISM_FORGE_HOSTS", "git.acme.test=forgejo"),
            patch.object(forge.settings, "FORGEJO_TOKEN", "fjpat-example"),
        ):
            self.assertIsInstance(forge.forge_for("https://github.com/org/board.git"), forge.GitHubForge)
            self.assertIsInstance(forge.forge_for("https://gitlab.com/org/board.git"), forge.GitLabForge)
            self.assertIsInstance(forge.forge_for("https://git.acme.test/org/board.git"), forge.ForgejoForge)

    def test_forgejo_remove_release_and_tag(self) -> None:
        calls: list[tuple[str, str]] = []

        def request(method, url, **_kwargs):  # noqa: ANN001
            calls.append((method, url))
            return _Response(204)

        with (
            patch.object(forge.settings, "PRISM_FORGE_HOSTS", "git.acme.test=forgejo"),
            patch.object(forge.settings, "FORGEJO_TOKEN", "fjpat-example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            forge.remove_release("https://git.acme.test/org/board.git", "v1.0.0", with_tag=True)
        self.assertEqual(
            calls,
            [
                ("DELETE", "https://git.acme.test/api/v1/repos/org/board/releases/tags/v1.0.0"),
                ("DELETE", "https://git.acme.test/api/v1/repos/org/board/tags/v1.0.0"),
            ],
        )

    def test_github_remove_release_finds_the_release_by_tag_and_deletes_it(self) -> None:
        calls: list[tuple[str, str]] = []

        def request(method, url, **_kwargs):  # noqa: ANN001
            calls.append((method, url))
            if method == "GET":
                return _Response(200, {"id": 42})
            return _Response(204)

        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            forge.remove_release("https://github.com/org/board.git", "v1.0.0")
        self.assertEqual(calls[0], ("GET", "https://api.github.com/repos/org/board/releases/tags/v1.0.0"))
        self.assertEqual(calls[1], ("DELETE", "https://api.github.com/repos/org/board/releases/42"))

    def test_gitlab_remove_release_deletes_by_tag(self) -> None:
        calls: list[tuple[str, str]] = []

        def request(method, url, **_kwargs):  # noqa: ANN001
            calls.append((method, url))
            return _Response(200, {})

        with (
            patch.object(forge.settings, "GITLAB_TOKEN", "glpat-example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            forge.remove_release("https://gitlab.com/group/board.git", "v1.0.0")
        self.assertEqual(calls, [("DELETE", "https://gitlab.com/api/v4/projects/group%2Fboard/releases/v1.0.0")])

    def test_github_remove_release_with_tag_deletes_the_tag_ref(self) -> None:
        calls: list[tuple[str, str]] = []

        def request(method, url, **_kwargs):  # noqa: ANN001
            calls.append((method, url))
            if method == "GET":
                return _Response(200, {"id": 42})
            return _Response(204)

        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            forge.remove_release("https://github.com/org/board.git", "v1.0.0", with_tag=True)
        self.assertEqual(calls[-1], ("DELETE", "https://api.github.com/repos/org/board/git/refs/tags/v1.0.0"))

    def test_gitlab_remove_release_with_tag_deletes_the_repository_tag(self) -> None:
        calls: list[tuple[str, str]] = []

        def request(method, url, **_kwargs):  # noqa: ANN001
            calls.append((method, url))
            return _Response(200, {})

        with (
            patch.object(forge.settings, "GITLAB_TOKEN", "glpat-example"),
            patch.object(forge.requests, "request", side_effect=request),
        ):
            forge.remove_release("https://gitlab.com/group/board.git", "v1.0.0", with_tag=True)
        self.assertEqual(
            calls,
            [
                ("DELETE", "https://gitlab.com/api/v4/projects/group%2Fboard/releases/v1.0.0"),
                ("DELETE", "https://gitlab.com/api/v4/projects/group%2Fboard/repository/tags/v1.0.0"),
            ],
        )

    def test_remove_release_is_best_effort(self) -> None:
        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", return_value=_Response(500, {"message": "down"})),
        ):
            forge.remove_release("https://github.com/org/board.git", "v1.0.0")

    def test_a_forge_failure_other_than_404_reads_as_no_tag(self) -> None:
        with (
            patch.object(forge.settings, "GITHUB_TOKEN", "ghp_example"),
            patch.object(forge.requests, "request", return_value=_Response(500, {"message": "down"})),
        ):
            self.assertFalse(forge.tag_exists("https://github.com/org/board.git", "v1.0.0"))


if __name__ == "__main__":
    unittest.main()
