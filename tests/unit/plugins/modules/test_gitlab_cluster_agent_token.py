# Copyright (c) 2026, Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import json
from unittest.mock import MagicMock, call

import gitlab
import pytest
from ansible_collections.community.internal_test_tools.tests.unit.plugins.modules.utils import set_module_args
from httmock import HTTMock, all_requests, response

from ansible_collections.community.general.plugins.modules import gitlab_cluster_agent_token


@pytest.fixture
def client(mocker):
    client = MagicMock()
    mocker.patch.object(gitlab_cluster_agent_token, "gitlab_authentication", return_value=client)
    project = client.projects.get.return_value
    project.id = 42
    agent = MagicMock()
    agent.id = 8
    agent.name = "agent"
    project.cluster_agents.list.return_value = [agent]
    client.http_list.return_value = []
    client.http_post.return_value = {"id": 2, "name": "key", "description": "old", "token": "secret"}
    return client


def run_module(capsys, **kwargs):
    args = {"api_token": "credential", "project": "group/project", "agent": "agent", "name": "key"}
    args.update(kwargs)
    with set_module_args(args), pytest.raises(SystemExit):
        gitlab_cluster_agent_token.main()
    return json.loads(capsys.readouterr().out)


def old_token():
    return {"id": 1, "name": "key", "description": "old"}


@pytest.mark.parametrize("check", [False, True])
def test_create(client, capsys, check):
    result = run_module(capsys, description="new", _ansible_check_mode=check)
    assert result["changed"] is True
    client.http_list.assert_called_once_with("/projects/42/cluster_agents/8/tokens", iterator=True, per_page=100)
    if check:
        client.http_post.assert_not_called()
    else:
        client.http_post.assert_called_once_with(
            "/projects/42/cluster_agents/8/tokens", post_data={"name": "key", "description": "new"}
        )
        assert result["agent_token"]["token"] == "secret"


def test_existing_and_description_mismatch(client, capsys):
    client.http_list.return_value = [old_token()]
    assert run_module(capsys)["changed"] is False
    result = run_module(capsys, description="different")
    assert result["failed"] is True
    assert "rotate=true" in result["msg"]
    client.http_post.assert_not_called()
    client.http_delete.assert_not_called()


@pytest.mark.parametrize("check", [False, True])
def test_revoke(client, capsys, check):
    client.http_list.return_value = [old_token()]
    assert run_module(capsys, state="absent", _ansible_check_mode=check)["changed"] is True
    if check:
        client.http_delete.assert_not_called()
    else:
        client.http_delete.assert_called_once_with("/projects/42/cluster_agents/8/tokens/1")


@pytest.mark.parametrize("strategy", ["create_before_revoke", "revoke_before_create"])
def test_rotation_order(client, capsys, strategy):
    client.http_list.return_value = [old_token()]
    result = run_module(capsys, rotate=True, rotation_strategy=strategy)
    assert result["changed"] is True
    assert result["agent_token"]["token"] == "secret"
    create = call.http_post("/projects/42/cluster_agents/8/tokens", post_data={"name": "key", "description": "old"})
    revoke = call.http_delete("/projects/42/cluster_agents/8/tokens/1")
    calls = [item for item in client.mock_calls if item in (create, revoke)]
    assert calls == ([create, revoke] if strategy == "create_before_revoke" else [revoke, create])


def test_check_mode_does_not_rotate(client, capsys):
    client.http_list.return_value = [old_token()]
    assert run_module(capsys, rotate=True, _ansible_check_mode=True)["changed"] is True
    client.http_delete.assert_not_called()
    client.http_post.assert_not_called()


def test_capacity_failure_preserves_tokens(client, capsys):
    client.http_list.return_value = [old_token(), {"id": 3, "name": "other", "description": None}]
    result = run_module(capsys, rotate=True)
    assert result["failed"] is True
    assert "two active tokens" in result["msg"]
    client.http_post.assert_not_called()
    client.http_delete.assert_not_called()


def test_revoke_first_works_with_two_active_tokens(client, capsys):
    client.http_list.return_value = [old_token(), {"id": 3, "name": "other", "description": None}]
    result = run_module(capsys, rotate=True, rotation_strategy="revoke_before_create")
    assert result["changed"] is True
    client.http_delete.assert_called_once_with("/projects/42/cluster_agents/8/tokens/1")
    client.http_post.assert_called_once()


def test_duplicate_name_fails(client, capsys):
    client.http_list.return_value = [old_token(), {"id": 2, "name": "key", "description": None}]
    assert run_module(capsys, state="absent")["failed"] is True
    client.http_delete.assert_not_called()


def test_create_first_failure_preserves_old_token(client, capsys):
    client.http_list.return_value = [old_token()]
    client.http_post.side_effect = gitlab.exceptions.GitlabHttpError("Forbidden", 403)
    result = run_module(capsys, rotate=True)
    assert result["failed"] is True
    client.http_delete.assert_not_called()


def test_create_then_revoke_failure_returns_secret(client, capsys):
    client.http_list.return_value = [old_token()]
    client.http_delete.side_effect = gitlab.exceptions.GitlabHttpError("Forbidden", 403)
    result = run_module(capsys, rotate=True)
    assert result["failed"] and result["changed"]
    assert result["agent_token"]["token"] == "secret"
    assert result["old_token_id"] == 1
    assert "both tokens may be active" in result["msg"]


def test_revoke_then_create_failure_reports_partial_change(client, capsys):
    client.http_list.return_value = [old_token()]
    client.http_post.side_effect = gitlab.exceptions.GitlabHttpError("Forbidden", 403)
    result = run_module(capsys, rotate=True, rotation_strategy="revoke_before_create")
    assert result["failed"] and result["changed"]
    assert "Old token was revoked" in result["msg"]
    client.http_delete.assert_called_once()


def test_project_error_is_reported(client, capsys):
    client.projects.get.side_effect = gitlab.exceptions.GitlabGetError("Forbidden", 403)
    result = run_module(capsys)
    assert result["failed"] is True
    assert "Forbidden" in result["msg"]


def test_real_client_reads_all_token_pages(mocker, capsys):
    seen = []

    @all_requests
    def api(url, request):
        seen.append(request.url)
        headers = {"Content-Type": "application/json"}
        if url.path.endswith("/tokens"):
            if "page=2" in url.query:
                data = [old_token()]
            else:
                data = [{"id": 3, "name": "other", "description": None}]
                headers["Link"] = '<http://localhost/api/v4/projects/42/cluster_agents/8/tokens?page=2>; rel="next"'
        elif url.path.endswith("/cluster_agents"):
            data = [{"id": 8, "name": "agent"}]
        else:
            data = {"id": 42}
        return response(200, json.dumps(data), headers, request=request)

    mocker.patch.object(
        gitlab_cluster_agent_token, "gitlab_authentication", return_value=gitlab.Gitlab("http://localhost")
    )
    with HTTMock(api):
        result = run_module(capsys)
    assert result["changed"] is False
    assert result["agent_token"]["id"] == 1
    assert any("/tokens?page=2" in url for url in seen)
