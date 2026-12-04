#!/usr/bin/python

# Copyright (c) 2026, Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

DOCUMENTATION = r"""
module: gitlab_cluster_agent
short_description: Manage GitLab Kubernetes agent registrations
version_added: 14.2.0
description:
  - Registers and deletes GitLab Kubernetes agents in a project.
  - This module does not manage agent configuration files or receptive agent URL configurations.
  - The authenticated GitLab user must have permission to manage agents in the project.
author:
  - Felix Grzelka (@felix-grzelka)
requirements:
  - python-gitlab >= 4.13.0
extends_documentation_fragment:
  - community.general._auth_basic
  - community.general._gitlab
  - community.general._attributes
attributes:
  check_mode:
    support: full
  diff_mode:
    support: none
options:
  project:
    description:
      - Project ID or full project path.
    type: str
    required: true
  name:
    description:
      - Name of the agent.
    type: str
    required: true
  state:
    description:
      - Desired state of the agent registration.
    type: str
    choices: [present, absent]
    default: present
"""

EXAMPLES = r"""
- name: Register an agent
  community.general.gitlab_cluster_agent:
    api_url: https://gitlab.example.com
    api_token: "{{ gitlab_api_token }}"
    project: group/project
    name: production

- name: Delete an agent
  community.general.gitlab_cluster_agent:
    api_url: https://gitlab.example.com
    api_token: "{{ gitlab_api_token }}"
    project: group/project
    name: production
    state: absent
"""

RETURN = r"""
agent:
  description:
    - Agent metadata returned by GitLab.
    - Not returned when an agent would be created in check mode.
  returned: success and the agent exists
  type: dict
"""

import typing as t

from ansible.module_utils.api import basic_auth_argument_spec
from ansible.module_utils.basic import AnsibleModule

from ansible_collections.community.general.plugins.module_utils._gitlab import (
    auth_argument_spec,
    gitlab,
    gitlab_authentication,
    list_all_kwargs,
)

if t.TYPE_CHECKING:  # pragma: no cover
    from ansible_collections.community.general.plugins.module_utils._typing import ArgumentSpecT


def get_argument_spec() -> ArgumentSpecT:
    spec = basic_auth_argument_spec()
    spec.update(auth_argument_spec())
    spec.update(
        project=dict(type="str", required=True),
        name=dict(type="str", required=True),
        state=dict(type="str", choices=["present", "absent"], default="present"),
    )
    return spec


def main():
    module = AnsibleModule(
        argument_spec=get_argument_spec(),
        mutually_exclusive=[
            ["api_username", "api_token"],
            ["api_username", "api_oauth_token"],
            ["api_username", "api_job_token"],
            ["api_token", "api_oauth_token"],
            ["api_token", "api_job_token"],
            ["api_oauth_token", "api_job_token"],
        ],
        required_together=[["api_username", "api_password"]],
        required_one_of=[["api_username", "api_token", "api_oauth_token", "api_job_token"]],
        supports_check_mode=True,
    )
    client = gitlab_authentication(module, min_version="4.13.0")
    name = module.params["name"]
    try:
        project = client.projects.get(module.params["project"])
        agents = [agent for agent in project.cluster_agents.list(**list_all_kwargs) if agent.name == name]
        if len(agents) > 1:
            module.fail_json(msg=f"Multiple agents named {name!r} exist in the project")
        agent = agents[0] if agents else None
        if module.params["state"] == "absent":
            if agent is not None and not module.check_mode:
                agent.delete()
            module.exit_json(changed=agent is not None)
        if agent is None:
            if module.check_mode:
                module.exit_json(changed=True)
            agent = project.cluster_agents.create({"name": name})
            module.exit_json(changed=True, agent=agent.attributes)
        module.exit_json(changed=False, agent=agent.attributes)
    except gitlab.exceptions.GitlabError as exc:
        module.fail_json(msg=f"Failed to manage cluster agent: {exc}")


if __name__ == "__main__":
    main()
