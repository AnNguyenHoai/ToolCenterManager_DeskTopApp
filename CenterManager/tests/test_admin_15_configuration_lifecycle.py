from pathlib import Path
SRC=Path("src/centermanager")
def read(p): return (SRC/p).read_text(encoding="utf-8")
def test_configuration_service_lifecycle_contract():
    s=read("services/configuration_service.py")
    for token in ("class ConfigurationService","def load","def validate","def save","ConfigurationValidationError","restart_required"):
        assert token in s
def test_configuration_validation_rules():
    s=read("services/configuration_service.py")
    for token in ("ZoneInfo","academic_year","currency","lock_timeout","heartbeat_interval"):
        assert token in s
def test_settings_page_uses_injected_configuration_service():
    s=read("ui/admin_workspace/settings_page.py")
    assert "configuration_service" in s
    assert "self._configuration_service = configuration_service" in s
    assert "self._configuration_service.load()" in s
    assert "self._configuration_service.save(" in s
    assert "ConfigurationService(" not in s
