import pytest

from devin_acp import AcpBridge


def test_invalid_permission_mode_rejected():
    with pytest.raises(ValueError):
        AcpBridge("/tmp", permission_mode="read-only")
