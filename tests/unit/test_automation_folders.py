from unittest.mock import patch

import pytest

from scripts.automation import folders


def test_folder_keys(tmp_path):
    with patch.object(folders.os, "startfile", create=True) as launch:
        for key, relative in folders.FOLDERS.items():
            target = tmp_path / relative
            target.mkdir(parents=True)
            assert folders.open_folder(key, tmp_path) == {"opened": relative}
            launch.assert_called_with(str(target.resolve()), "open")


@pytest.mark.parametrize(
    "bad", ["..", "C:/Windows", "models/../scripts", "", None, ["pdf"]]
)
def test_arbitrary_path_refused(tmp_path, bad):
    with pytest.raises(ValueError):
        folders.open_folder(bad, tmp_path)


def test_missing_folder(tmp_path):
    with pytest.raises(ValueError):
        folders.open_folder("models", tmp_path)


def test_registered_model_folder(tmp_path):
    mid = "m-" + "a" * 20
    directory = tmp_path / folders.FOLDERS["models"] / mid
    directory.mkdir(parents=True)
    car = directory / "2022 Maybach.blend"
    car.touch()
    models = [{"asset_id": mid, "file": str(car.relative_to(tmp_path))}]
    with patch.object(folders.os, "startfile", create=True) as launch:
        folders.open_model_folder(mid, models, tmp_path)
        launch.assert_called_once_with(str(directory), "open")
        launch.reset_mock()
        for invalid in [None, "../", mid + "a", []]:
            with pytest.raises(ValueError):
                folders.open_model_folder(invalid, models, tmp_path)
        car.rename(tmp_path / car.name)
        with pytest.raises(ValueError):
            folders.open_model_folder(mid, models, tmp_path)
        models[0]["file"] = car.name
        with pytest.raises(ValueError):
            folders.open_model_folder(mid, models, tmp_path)
        launch.assert_not_called()
