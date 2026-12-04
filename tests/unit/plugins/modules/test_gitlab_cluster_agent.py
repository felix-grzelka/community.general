# Copyright (c) 2026, Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import json
from unittest.mock import MagicMock

import gitlab
import pytest
from ansible_collections.community.internal_test_tools.tests.unit.plugins.modules.utils import set_module_args
from httmock import HTTMock, all_requests, response

from ansible_collections.community.general.plugins.modules import gitlab_cluster_agent


@pytest.fixture
def client(mocker):
    client = MagicMock()
    mocker.patch.object(gitlab_cluster_agent, "gitlab_authentication", return_value=client)
    return client


def run_module(capsys, **kwargs):
    args = {"api_token": "credential", "project": "group/project", "name": "agent"}
    args.update(kwargs)
    with set_module_args(args), pytest.raises(SystemExit):
        gitlab_cluster_agent.main()
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("check", [False, True])
def test_create_agent(client, capsys, check):
    agents = client.projects.get.return_value.cluster_agents
    agents.list.return_value = []
    agents.create.return_value.attributes = {"id": 10, "name": "agent"}
    result = run_module(capsys, _ansible_check_mode=check)
    assert result["changed"] is True
    if check:
        agents.create.assert_not_called()
        assert "agent" not in result
    else:
        agents.create.assert_called_once_with({"name": "agent"})
        assert result["agent"]["id"] == 10
    assert agents.list.call_args.kwargs


@pytest.mark.parametrize(
    "state,check,changed", [("present", False, False), ("absent", False, True), ("absent", True, True)]
)
def test_existing_agent(client, capsys, state, check, changed):
    agent = MagicMock(name="existing")
    agent.name = "agent"
    agent.attributes = {"id": 10, "name": "agent"}
    client.projects.get.return_value.cluster_agents.list.return_value = [agent]
    result = run_module(capsys, state=state, _ansible_check_mode=check)
    assert result["changed"] is changed
    if state == "absent" and not check:
        agent.delete.assert_called_once()
    else:
        agent.delete.assert_not_called()


def test_missing_agent_absent(client, capsys):
    client.projects.get.return_value.cluster_agents.list.return_value = []
    assert run_module(capsys, state="absent")["changed"] is False


def test_project_error_is_reported(client, capsys):
    client.projects.get.side_effect = gitlab.exceptions.GitlabGetError("Forbidden", 403)
    result = run_module(capsys)
    assert result["failed"] is True
    assert "Forbidden" in result["msg"]


def test_real_client_reads_all_agent_pages(mocker, capsys):
    seen = []

    @all_requests
    def api(url, request):
        seen.append(request.url)
        headers = {"Content-Type": "application/json"}
        if url.path.startswith("/api/v4/projects/") and "/cluster_agents" not in url.path:
            data = {"id": 42}
        elif "page=2" in url.query:
            data = [{"id": 10, "name": "agent"}]
        else:
            data = [{"id": 9, "name": "other"}]
            headers["Link"] = '<http://localhost/api/v4/projects/42/cluster_agents?page=2>; rel="next"'
        return response(200, json.dumps(data), headers, request=request)

    mocker.patch.object(gitlab_cluster_agent, "gitlab_authentication", return_value=gitlab.Gitlab("http://localhost"))
    with HTTMock(api):
        result = run_module(capsys)
    assert result["changed"] is False
    assert result["agent"]["id"] == 10
    assert any("page=2" in url for url in seen)
