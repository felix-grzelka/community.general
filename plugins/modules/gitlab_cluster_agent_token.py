#!/usr/bin/python

# Copyright (c) 2026, Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

DOCUMENTATION = r"""
module: gitlab_cluster_agent_token
short_description: Manage GitLab Kubernetes agent tokens
version_added: 14.2.0
description:
  - Creates, revokes, and explicitly rotates tokens for a registered GitLab Kubernetes agent.
  - GitLab returns a token secret only when the token is created; it cannot be retrieved later.
  - Use C(no_log) on tasks that create or rotate a token, and store the returned secret securely.
  - GitLab allows at most two active tokens per agent. Create-before-revoke rotation requires a free slot.
  - Rotation revokes the old token before this module returns; clients must be updated with the new secret,
    so rotation can interrupt connectivity.
  - If creating a replacement succeeds but revocation fails, the task fails and returns the replacement in
    RV(agent_token), including its one-time secret, and the old token ID in RV(old_token_id).
    Both tokens may remain active. Resolve this using the GitLab API before retrying.
  - If revoking the old token succeeds but creating its replacement fails, the task fails and the old token
    remains revoked.
  - Creating and revoking tokens requires the Maintainer or Owner role in the project.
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
  agent:
    description:
      - Name of the registered agent.
    type: str
    required: true
  name:
    description:
      - Name of the agent token.
    type: str
    required: true
  description:
    description:
      - Description of the agent token.
      - If omitted when rotating an existing token, its current description is preserved.
      - A mismatch with an existing token fails unless O(rotate=true).
    type: str
  state:
    description:
      - Desired state of the token.
    type: str
    choices: [present, absent]
    default: present
  rotate:
    description:
      - When V(true), replace an existing token on every run.
      - When no matching token exists, a token is created.
    type: bool
    default: false
  rotation_strategy:
    description:
      - Order in which an existing token is replaced when O(rotate=true).
    type: str
    choices:
      create_before_revoke: Create the replacement before revoking the existing token.
      revoke_before_create: Revoke the existing token before creating the replacement.
    default: create_before_revoke
"""

EXAMPLES = r"""
- name: Create an agent token
  community.general.gitlab_cluster_agent_token:
    api_url: https://gitlab.example.com
    api_token: "{{ gitlab_api_token }}"
    project: group/project
    agent: production
    name: production-token
  register: agent_token_result
  no_log: true

- name: Rotate an agent token
  community.general.gitlab_cluster_agent_token:
    api_url: https://gitlab.example.com
    api_token: "{{ gitlab_api_token }}"
    project: group/project
    agent: production
    name: production-token
    rotate: true
    rotation_strategy: create_before_revoke
  register: rotated_agent_token
  no_log: true

- name: Revoke an agent token
  community.general.gitlab_cluster_agent_token:
    api_url: https://gitlab.example.com
    api_token: "{{ gitlab_api_token }}"
    project: group/project
    agent: production
    name: production-token
    state: absent
"""

RETURN = r"""
agent_token:
  description:
    - Token metadata returned by GitLab.
    - The C(token) field is only returned when a token is created, including when revocation fails after creation.
    - Not returned when a token would be created or rotated in check mode.
  returned: when a token is present or created
  type: dict
old_token_id:
  description: ID of the old token when a replacement is created but revocation fails.
  returned: failure after creating the replacement
  type: int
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
        agent=dict(type="str", required=True),
        name=dict(type="str", required=True),
        description=dict(type="str"),
        state=dict(type="str", choices=["present", "absent"], default="present"),
        rotate=dict(type="bool", default=False),
        rotation_strategy=dict(
            type="str", choices=["create_before_revoke", "revoke_before_create"], default="create_before_revoke"
        ),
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
    if module.params["state"] == "absent" and (module.params["rotate"] or module.params["description"] is not None):
        module.fail_json(msg="rotate and description cannot be used with state=absent")
    client = gitlab_authentication(module, min_version="4.13.0")
    name = module.params["name"]
    try:
        project = client.projects.get(module.params["project"])
        agents = [
            item for item in project.cluster_agents.list(**list_all_kwargs) if item.name == module.params["agent"]
        ]
        if len(agents) != 1:
            module.fail_json(msg=f"Expected one agent named {module.params['agent']!r}, found {len(agents)}")
        path = f"/projects/{project.id}/cluster_agents/{agents[0].id}/tokens"
        tokens = list(client.http_list(path, iterator=True, per_page=100))
        matches = [item for item in tokens if item["name"] == name]
        if len(matches) > 1:
            module.fail_json(msg=f"Multiple active tokens named {name!r} exist for the agent")
        token = matches[0] if matches else None
        if module.params["state"] == "absent":
            if token is not None and not module.check_mode:
                client.http_delete(f"{path}/{token['id']}")
            module.exit_json(changed=token is not None)
        rotate = module.params["rotate"] and token is not None
        description = module.params["description"]
        if token is not None and not rotate:
            if description is not None and description != token["description"]:
                module.fail_json(msg="Token description differs; use rotate=true to replace the token")
            module.exit_json(changed=False, agent_token=token)
        if token is not None and description is None:
            description = token["description"]
        create_first = token is None or module.params["rotation_strategy"] == "create_before_revoke"
        if create_first and len(tokens) >= 2:
            module.fail_json(msg="Cannot create a token: the agent already has two active tokens")
        if module.check_mode:
            module.exit_json(changed=True)
        data = {"name": name}
        if description is not None:
            data["description"] = description
        if token is not None and not create_first:
            client.http_delete(f"{path}/{token['id']}")
            try:
                replacement = client.http_post(path, post_data=data)
            except gitlab.exceptions.GitlabError as exc:
                module.fail_json(changed=True, msg=f"Old token was revoked but creating its replacement failed: {exc}")
        else:
            replacement = client.http_post(path, post_data=data)
            if token is not None:
                try:
                    client.http_delete(f"{path}/{token['id']}")
                except gitlab.exceptions.GitlabError as exc:
                    module.fail_json(
                        changed=True,
                        msg=f"Replacement was created but revoking the old token failed: {exc}; both tokens may be active",
                        agent_token=replacement,
                        old_token_id=token["id"],
                    )
        module.exit_json(changed=True, agent_token=replacement)
    except gitlab.exceptions.GitlabError as exc:
        module.fail_json(msg=f"Failed to manage cluster agent token: {exc}")


if __name__ == "__main__":
    main()
