#!/usr/bin/env python3
"""
Integration test for the authentication flow.
Tests the complete flow: flow auth login -> validate user in config.
"""

import pytest
from flow_sdk.cli.app_config import get_user, clear_user
from flow_sdk.cli.auth.hub_login import delete_api_key


@pytest.fixture(autouse=True)
def cleanup_auth():
    """Clean up authentication before and after each test."""
    # Clean up before test
    clear_user()
    delete_api_key()

    yield

    # Clean up after test
    clear_user()
    delete_api_key()


def test_user_config_persistence():
    """
    Test that user data persists in config after setting.
    """
    from flow_sdk.cli.app_config import set_user, get_user, clear_user

    test_user = {
        "id": "test_123",
        "name": "TestMachine",
        "email": "test@example.com"
    }

    # Set user
    set_user(test_user)

    # Get user and validate (set_user normalizes via set_principal, stamping type and typeid)
    retrieved_user = get_user()
    assert retrieved_user == {**test_user, "type": "user", "typeid": "user-test_123"}, "User data should persist"

    # Clear user
    clear_user()

    # Validate cleared
    assert get_user() is None, "User should be cleared"


if __name__ == "__main__":
    # Run tests with pytest
    pytest.main([__file__, "-v", "-s"])
