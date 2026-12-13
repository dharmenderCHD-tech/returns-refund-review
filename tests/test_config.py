from app.config import load_project_environment


def test_project_environment_file_is_the_local_configuration_source(
    monkeypatch, tmp_path
):
    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=sqlite:///olist.sqlite3\n")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///shell.sqlite3")
    monkeypatch.setenv("SECRET_KEY", "shell-secret")

    environment = load_project_environment(env_file)

    assert environment["DATABASE_URL"] == "sqlite:///olist.sqlite3"
    assert environment.get("SECRET_KEY") is None
