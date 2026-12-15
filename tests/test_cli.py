import os

from aiida_restapi.cli.main import cli


def test_start_accepts_explicit_profile(monkeypatch):
    loaded_profiles = []
    uvicorn_calls = []
    os.environ.pop('AIIDA_RESTAPI_PROFILE', None)

    def load_profile(profile):
        loaded_profiles.append(profile)

    monkeypatch.setattr('aiida.load_profile', load_profile)
    monkeypatch.setattr(
        'uvicorn.run',
        lambda *args, **kwargs: uvicorn_calls.append((args, kwargs)),
    )

    from click.testing import CliRunner

    try:
        result = CliRunner().invoke(cli, ['start', '--profile', 'production', '--port', '8123'])

        assert result.exit_code == 0
        assert loaded_profiles == ['production']
        assert os.environ['AIIDA_RESTAPI_PROFILE'] == 'production'
        assert uvicorn_calls[0][1]['port'] == 8123
    finally:
        os.environ.pop('AIIDA_RESTAPI_PROFILE', None)
