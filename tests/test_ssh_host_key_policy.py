"""Tests for the SSH host-key policy used by Computer operations."""

import pytest

from aiida_restapi.services.computer import has_strict_ssh_host_key_policy


@pytest.mark.parametrize(
    ('options', 'expected'),
    [
        ({}, True),
        ({'key_policy': 'RejectPolicy'}, True),
        ({'key_policy': 'WarningPolicy'}, False),
        ({'key_policy': 'AutoAddPolicy'}, False),
        ({'key_policy': None}, False),
    ],
)
def test_host_key_policy(options, expected):
    assert has_strict_ssh_host_key_policy(options) is expected
