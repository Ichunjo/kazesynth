"""The shutdown commands. The tests never call the system: ``fake_power`` replaces those functions."""

from kazesynth.ipc import power


def test_shutdown_commands() -> None:
    assert power.shutdown_command("win32") == ["shutdown", "/s", "/t", "60", "/c", power.SHUTDOWN_MESSAGE]
    assert power.shutdown_command("linux") == ["shutdown", "-h", "+1", power.SHUTDOWN_MESSAGE]
    assert power.cancel_command("win32") == "shutdown /a"
    assert power.cancel_command("linux") == "shutdown -c"
