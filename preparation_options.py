"""Shared source-selection rules for the runner and preparation frontend."""

from pathlib import Path


def bundled_model_reference(root):
    current = root / "model_reference_26_11_2026"
    if (current / "manifest.json").is_file():
        return current
    return root / "model_reference_2_11_2026"


def portable_reference_path(configured, default):
    path = Path(configured)
    legacy = default.with_name("model_reference")
    if (path.resolve() == legacy.resolve() or
            (path.name in {legacy.name, "model_reference_2_11_2026", "model_reference_26_11_2026"}
             and not (path / "manifest.json").is_file())):
        return default
    return path


def vre_profiles_required(sectors, *, model_export=True, model_ready_package=True,
                          require_model_ready=False, existing_only=False):
    return ("power" in sectors and model_export and not existing_only
            and (model_ready_package or require_model_ready))


def skip_vre_for_config(config):
    required = vre_profiles_required(
        ["power"] if config.get("sector_power") else [],
        model_export=config.get("model_export", True),
        model_ready_package=config.get("model_ready_package", True),
        require_model_ready=config.get("require_model_ready", True),
        existing_only=config.get("input_action", "generate") != "generate",
    )
    return bool(config.get("skip_vre")) and not required


def hydro_profiles_required(sectors, **options):
    """A complete power input case needs hydro as well as wind/solar curves."""
    return vre_profiles_required(sectors, **options)


def skip_hydro_for_config(config):
    required = hydro_profiles_required(
        ["power"] if config.get("sector_power") else [],
        model_export=config.get("model_export", True),
        model_ready_package=config.get("model_ready_package", True),
        require_model_ready=config.get("require_model_ready", True),
        existing_only=config.get("input_action", "generate") != "generate",
    )
    return bool(config.get("skip_hydro")) and not required
