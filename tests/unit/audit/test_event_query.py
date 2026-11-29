# -*- coding: utf-8 -*-
# Copyright (c) 2026, Ansible Content Engineering Team
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

from pathlib import Path

import pytest
import yaml


@pytest.fixture(scope="module")
def query_document():
    query_file = Path(__file__).resolve().parents[3] / "extensions/audit/event_query.yml"
    with query_file.open() as handle:
        document = yaml.safe_load(handle)
    return document


def test_audit_query_document(query_document):
    assert set(query_document) == {"ansible.oci.*"}
    query = query_document["ansible.oci.*"]["query"]
    assert isinstance(query, str)
    assert query.strip()


@pytest.fixture(scope="module")
def audit_query(query_document):
    jq = pytest.importorskip("jq", reason="jq is optional for audit output checks")
    return jq.compile(query_document["ansible.oci.*"]["query"])


def expected_record(identifier, name, bucket, node_type):
    return {
        "name": identifier,
        "canonical_facts": {"id": identifier},
        "facts": {
            "name": name,
            "infra_type": "public_cloud",
            "infra_bucket": bucket,
            "device_type": node_type,
            "node_type": node_type,
        },
    }


@pytest.mark.parametrize(
    "module_output, expected",
    [
        pytest.param(
            {"changed": False, "resource": {
                "id": "ocid1.instance.oc1..server1", "name": "server1",
                "compartment_id": "ocid1.compartment.oc1..example",
            }},
            [expected_record("ocid1.instance.oc1..server1", "server1", "compute", "instance")],
            id="oci_instance",
        ),
        pytest.param(
            {"changed": True, "action": "reset", "resource": {
                "id": "ocid1.instance.oc1..server1", "name": "server1",
            }},
            [expected_record("ocid1.instance.oc1..server1", "server1", "compute", "instance")],
            id="oci_instance_actions_reset",
        ),
        pytest.param(
            {"instances": [
                {"id": "ocid1.instance.oc1..server1", "name": "server1"},
                {"id": "ocid1.instance.oc1..server2"},
            ]},
            [
                expected_record("ocid1.instance.oc1..server1", "server1", "compute", "instance"),
                expected_record("ocid1.instance.oc1..server2", "ocid1.instance.oc1..server2", "compute", "instance"),
            ],
            id="oci_instance_info",
        ),
        pytest.param(
            {"vcns": [{"id": "ocid1.vcn.oc1..network1", "name": "network1"}]},
            [expected_record("ocid1.vcn.oc1..network1", "network1", "networking", "vcn")],
            id="oci_network_vcn_info",
        ),
        pytest.param(
            {"resource": {"topic_id": "ocid1.onstopic.oc1..topic1", "name": "alerts"}},
            [expected_record("ocid1.onstopic.oc1..topic1", "alerts", "app_integration_messaging", "onstopic")],
            id="oci_notification_topic",
        ),
        pytest.param(
            {"users": [{"id": "scim-user-123", "ocid": "ocid1.user.oc1..user1", "name": "user1"}]},
            [expected_record("ocid1.user.oc1..user1", "user1", "security_identity", "user")],
            id="oci_identity_user_info",
        ),
        pytest.param(
            {"user_group_memberships": [{
                "membership_ocid": "ocid1.usergroupmembership.oc1..membership1",
                "user_ocid": "ocid1.user.oc1..user1",
                "group_id": "scim-group-123",
            }]},
            [expected_record(
                "ocid1.usergroupmembership.oc1..membership1",
                "ocid1.usergroupmembership.oc1..membership1",
                "security_identity", "usergroupmembership",
            )],
            id="oci_identity_user_group_membership_info",
        ),
    ],
)
def test_module_output_generates_audit_records(audit_query, module_output, expected):
    assert audit_query.input_value(module_output).all() == expected


@pytest.mark.parametrize(
    "results_key, node_type, bucket",
    [
        pytest.param("vaults", "vault", "security_identity", id="oci_vault"),
        pytest.param("vault_keys", "key", "security_identity", id="oci_vault_key"),
        pytest.param("vault_secrets", "vaultsecret", "security_identity", id="oci_vault_secret"),
        pytest.param("instance_console_histories", "consolehistory", "compute", id="oci_instance_console_history"),
    ],
)
@pytest.mark.parametrize("info", [False, True], ids=["resource", "info"])
def test_new_resource_modules_generate_audit_records(audit_query, results_key, node_type, bucket, info):
    identifier = "ocid1.{0}.oc1..example".format(node_type)
    resource = {"id": identifier, "name": "example", "compartment_id": "ocid1.compartment.oc1..parent"}
    module_output = {results_key: [resource]} if info else {"resource": resource}

    assert audit_query.input_value(module_output).all() == [
        expected_record(identifier, "example", bucket, node_type),
    ]


@pytest.mark.parametrize("info", [False, True], ids=["reset", "info"])
def test_password_modules_identify_the_user(audit_query, info):
    resource = {
        "user_id": "scim-user-123",
        "user_ocid": "ocid1.user.oc1..user1",
        "user_name": "user1",
        "domain_id": "ocid1.domain.oc1..parent",
    }
    if info:
        resource["password_state"] = {"expired": False}
        module_output = {"ui_passwords": [resource]}
    else:
        resource["password"] = "temporary-password"
        module_output = {"changed": True, "action": "reset", "resource": resource}

    assert audit_query.input_value(module_output).all() == [
        expected_record("ocid1.user.oc1..user1", "user1", "security_identity", "user"),
    ]


@pytest.mark.parametrize("include_resource", [False, True], ids=["without_wait", "search_summary"])
def test_compartment_moves_identify_only_the_moved_resource(audit_query, include_resource):
    identifier = "ocid1.instance.oc1..server1"
    module_output = {
        "changed": True,
        "resource_id": identifier,
        "previous_compartment_id": "ocid1.compartment.oc1..previous",
        "target_compartment_id": "ocid1.compartment.oc1..target",
        "work_request_id": "ocid1.workrequest.oc1..work1",
    }
    if include_resource:
        module_output["resource"] = {"identifier": identifier, "display_name": "server1"}

    assert audit_query.input_value(module_output).all() == [
        expected_record(identifier, "server1" if include_resource else identifier, "compute", "instance"),
    ]


def test_app_catalog_listings_generate_audit_records(audit_query):
    identifier = "ocid1.appcataloglisting.oc1..listing1"
    module_output = {"listings": [{"listing_id": identifier, "name": "example-image"}]}

    assert audit_query.input_value(module_output).all() == [
        expected_record(identifier, "example-image", "compute", "appcataloglisting"),
    ]


@pytest.mark.parametrize(
    "module_output",
    [
        pytest.param(
            {"buckets": [{"namespace": "example", "name": "bucket1",
                          "compartment_id": "ocid1.compartment.oc1..example"}]},
            id="bucket_summary_without_ocid",
        ),
        pytest.param({"resource": {"id": "short-rule-id"}}, id="non_ocid"),
        pytest.param({"resource": {"id": None}}, id="null_identity"),
        pytest.param({"changed": True}, id="no_resource"),
        pytest.param({"resource": {"name": "certificate1"}}, id="oci_loadbalancer_certificate"),
        pytest.param(
            {"agreements": [{"listing_id": "ocid1.appcataloglisting.oc1..listing1"}]},
            id="oci_app_catalog_resource_version_agreement_info",
        ),
        pytest.param(
            {"listing_resource_versions": [{
                "listing_id": "ocid1.appcataloglisting.oc1..listing1",
                "listing_resource_id": "ocid1.image.oc1..image1",
                "listing_resource_version": "1.0",
            }]},
            id="oci_app_catalog_resource_version_info",
        ),
        pytest.param(
            {"resource": {
                "listing_id": "ocid1.appcataloglisting.oc1..listing1",
                "listing_resource_id": "ocid1.image.oc1..image1",
                "listing_resource_version": "1.0",
                "compartment_id": "ocid1.compartment.oc1..parent",
            }},
            id="oci_app_catalog_subscription",
        ),
        pytest.param(
            {"resource": {"secret_id": "ocid1.vaultsecret.oc1..secret1", "version_number": 1}},
            id="oci_vault_secret_version",
        ),
        pytest.param(
            {"secret_versions": [{"secret_id": "ocid1.vaultsecret.oc1..secret1", "version_number": 1}]},
            id="oci_vault_secret_version_info",
        ),
        pytest.param(
            {"resource": {"membership_ocid": None, "user_ocid": "ocid1.user.oc1..parent"}},
            id="membership_without_ocid",
        ),
        pytest.param(
            {"resource": {"ocid": None, "user_ocid": "ocid1.user.oc1..parent"}},
            id="api_key_without_ocid",
        ),
        pytest.param(
            {"ui_passwords": [{"user_id": "scim-user-123", "user_ocid": None,
                               "domain_id": "ocid1.domain.oc1..parent"}]},
            id="password_user_without_ocid",
        ),
        pytest.param(
            {"action": "reset", "resource": {"user_id": "scim-user-123", "user_ocid": None,
                                              "domain_id": "ocid1.domain.oc1..parent"}},
            id="password_reset_without_user_ocid",
        ),
        pytest.param(
            {"failed": True, "resource_id": "ocid1.instance.oc1..server1"},
            id="failed_compartment_move_without_resource",
        ),
    ],
)
def test_output_without_resource_identity_generates_no_records(audit_query, module_output):
    assert audit_query.input_value(module_output).all() == []
