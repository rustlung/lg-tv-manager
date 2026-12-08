from fastapi.testclient import TestClient

from lg_tv_manager.config import Settings
from lg_tv_manager.main import create_app


def test_ui_page_and_local_assets():
    settings = Settings(_env_file=None, metrics_interval_seconds=7, history_retention_seconds=1800)
    with TestClient(create_app(settings)) as client:
        response = client.get("/")
        assert response.status_code == 200
        html = response.text
        for label in ("Главная", "Ресурсы", "Настройки", "Завершить все"):
            assert label in html
        assert 'data-refresh-ms="7000"' in html
        assert 'data-history-seconds="1800"' in html
        assert "192.168.0.146" in html
        assert "/static/app.js" in html
        assert 'src="https://' not in html.lower()
        assert client.get("/static/style.css").status_code == 200
        script = client.get("/static/app.js")
        assert script.status_code == 200
        assert "Переключиться" in script.text
        assert client.get("/static/charts.js").status_code == 200
