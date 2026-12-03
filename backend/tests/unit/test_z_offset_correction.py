"""Per-printer Z-offset added to the sliced plate's G29.1 Z."""

import hashlib
import os
import tempfile
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.app.schemas.printer import PrinterUpdate
from backend.app.utils.threemf_tools import Z_OFFSET_CORRECTION_DECIMALS, PlateGcode3mf


def _make_temp_path(suffix=".3mf") -> Path:
    fd, name = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    return Path(name)


def _make_3mf(plates: dict[int, str], *, with_md5: bool = True) -> Path:
    path = _make_temp_path()
    with zipfile.ZipFile(path, "w") as zf:
        stored = zipfile.ZipInfo("Metadata/plate_1.png")
        stored.compress_type = zipfile.ZIP_STORED
        zf.writestr(stored, b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        for plate_id, gcode in plates.items():
            name = f"Metadata/plate_{plate_id}.gcode"
            raw = gcode.encode("utf-8")
            zf.writestr(name, raw)
            if with_md5:
                digest = hashlib.md5(raw, usedforsecurity=False).hexdigest().upper().encode("ascii")
                zf.writestr(name + ".md5", b"STALE" if plate_id == min(plates) else digest)
    return path


def _read(path: Path, name: str) -> bytes:
    with zipfile.ZipFile(path, "r") as zf:
        return zf.read(name)


def _gcode(path: Path, plate_id: int = 1) -> str:
    return _read(path, f"Metadata/plate_{plate_id}.gcode").decode("utf-8")


def _rewrite(
    source: Path,
    plate_id: int,
    start: str | None,
    end: str | None,
    *,
    z_offset_correction: float | None = None,
) -> Path | None:
    """Snippets, then Z-offset, then one temp 3MF.

    A missing plate is None. Empty snippets together with a correction of
    None, 0, or a value that rounds to 0 do not write a temp file.
    """
    plate = PlateGcode3mf.open(source, plate_id)
    if plate is None:
        return None
    rounded = 0.0 if z_offset_correction is None else round(float(z_offset_correction), Z_OFFSET_CORRECTION_DECIMALS)
    with plate:
        plate.inject_start_end(start, end)
        plate.apply_z_offset(z_offset_correction)
        if not start and not end and rounded == 0.0:
            return None
        return plate.pack()


class TestZOffsetRewrite:
    def test_shifts_existing_z_refreshes_md5_and_leaves_source(self):
        gcode = "G28\nG29.1 Z0.020 ; keep this\nG1 X10\n"
        source = _make_3mf({1: gcode})
        original = source.read_bytes()
        result = None
        try:
            result = _rewrite(source, 1, None, None, z_offset_correction=-0.040)
            assert result is not None
            assert result != source
            assert source.read_bytes() == original

            rewritten = _gcode(result)
            assert "G29.1 Z-0.020 ; keep this" in rewritten
            assert "G29.1 Z0.020" not in rewritten

            gcode_bytes = _read(result, "Metadata/plate_1.gcode")
            sidecar = _read(result, "Metadata/plate_1.gcode.md5")
            expected = hashlib.md5(gcode_bytes, usedforsecurity=False).hexdigest().upper().encode("ascii")
            assert sidecar == expected
            with zipfile.ZipFile(result, "r") as zf:
                assert zf.getinfo("Metadata/plate_1.png").compress_type == zipfile.ZIP_STORED
        finally:
            source.unlink(missing_ok=True)
            if result:
                result.unlink(missing_ok=True)

    def test_stored_correction_of_0_013_writes_that_z(self):
        source = _make_3mf({1: "G29.1 Z0.000\n"})
        result = None
        try:
            result = _rewrite(source, 1, None, None, z_offset_correction=0.013)
            assert result is not None
            assert _gcode(result) == "G29.1 Z0.013\n"
            assert _gcode(source) == "G29.1 Z0.000\n"
        finally:
            source.unlink(missing_ok=True)
            if result:
                result.unlink(missing_ok=True)

    def test_inserts_before_nozzle_load_line(self):
        gcode = (
            "; MACHINE_START_GCODE_BEGIN\n"
            "G28\n"
            ";===== nozzle load line ===============================\n"
            "G1 X18 Y1\n"
            "; MACHINE_START_GCODE_END\n"
        )
        source = _make_3mf({1: gcode}, with_md5=False)
        result = None
        try:
            result = _rewrite(source, 1, None, None, z_offset_correction=0.013)
            assert result is not None
            rewritten = _gcode(result)
            assert rewritten.index("G29.1 Z0.013\n") < rewritten.index(";===== nozzle load line")
            between = rewritten.split(";===== nozzle load line", 1)[0]
            assert between.endswith("G29.1 Z0.013\n")
        finally:
            source.unlink(missing_ok=True)
            if result:
                result.unlink(missing_ok=True)

    def test_inserts_before_purge_line_when_that_comes_first(self):
        gcode = (
            "; MACHINE_START_GCODE_BEGIN\n"
            "G28\n"
            ";===== purge line =================\n"
            "G1 X10\n"
            ";===== nozzle load line ===============================\n"
            "; MACHINE_START_GCODE_END\n"
        )
        source = _make_3mf({1: gcode}, with_md5=False)
        result = None
        try:
            result = _rewrite(source, 1, None, None, z_offset_correction=-0.040)
            assert result is not None
            rewritten = _gcode(result)
            assert rewritten.index("G29.1 Z-0.040\n") < rewritten.index(";===== purge line")
            assert rewritten.index(";===== purge line") < rewritten.index(";===== nozzle load line")
        finally:
            source.unlink(missing_ok=True)
            if result:
                result.unlink(missing_ok=True)

    def test_inserts_before_machine_start_end_without_purge_comments(self):
        gcode = "; MACHINE_START_GCODE_BEGIN\nG28\n; MACHINE_START_GCODE_END\nG1 X10\n"
        source = _make_3mf({1: gcode}, with_md5=False)
        result = None
        try:
            result = _rewrite(source, 1, None, None, z_offset_correction=0.005)
            assert result is not None
            rewritten = _gcode(result)
            assert rewritten.index("G29.1 Z0.005\n") < rewritten.index("; MACHINE_START_GCODE_END")
            assert rewritten.split("; MACHINE_START_GCODE_END", 1)[0].endswith("G29.1 Z0.005\n")
        finally:
            source.unlink(missing_ok=True)
            if result:
                result.unlink(missing_ok=True)

    def test_purge_comment_outside_start_block_is_not_the_anchor(self):
        gcode = (
            "; MACHINE_START_GCODE_BEGIN\n"
            "G28\n"
            "; MACHINE_START_GCODE_END\n"
            ";===== nozzle load line ===============================\n"
        )
        source = _make_3mf({1: gcode}, with_md5=False)
        result = None
        try:
            result = _rewrite(source, 1, None, None, z_offset_correction=0.013)
            assert result is not None
            rewritten = _gcode(result)
            assert rewritten.index("G29.1 Z0.013\n") < rewritten.index("; MACHINE_START_GCODE_END")
            assert rewritten.index("; MACHINE_START_GCODE_END") < rewritten.index(";===== nozzle load line")
        finally:
            source.unlink(missing_ok=True)
            if result:
                result.unlink(missing_ok=True)

    def test_missing_marker_prepends_like_a_start_snippet(self):
        source = _make_3mf({1: "G28\nG1 X0\n"}, with_md5=False)
        result = None
        try:
            result = _rewrite(source, 1, None, None, z_offset_correction=0.013)
            assert result is not None
            assert _gcode(result).startswith("G29.1 Z0.013\nG28\n")
        finally:
            source.unlink(missing_ok=True)
            if result:
                result.unlink(missing_ok=True)

    def test_each_dispatch_rewrites_only_the_plate_being_started(self):
        plates = {
            1: "G28\nG29.1 Z0.010 ; plate 1\n",
            2: "G28\nG29.1 Z0.020 ; plate 2\n",
            3: "G28\nG29.1 Z0.030 ; plate 3\n",
        }
        source = _make_3mf(plates)
        results: list[Path] = []
        try:
            originals = {plate_id: _gcode(source, plate_id) for plate_id in plates}
            for plate_id in (1, 2, 3):
                rewritten_path = _rewrite(source, plate_id, None, None, z_offset_correction=0.005)
                assert rewritten_path is not None
                results.append(rewritten_path)
                for other in plates:
                    text = _gcode(rewritten_path, other)
                    if other == plate_id:
                        # 0.010+0.005=0.015, 0.020+0.005=0.025, 0.030+0.005=0.035
                        expected_z = f"Z{0.010 * other + 0.005:.{Z_OFFSET_CORRECTION_DECIMALS}f}"
                        assert expected_z in text
                        assert text != originals[other]
                    else:
                        assert text == originals[other]
                        assert _read(rewritten_path, f"Metadata/plate_{other}.gcode.md5") == _read(
                            source, f"Metadata/plate_{other}.gcode.md5"
                        )
            assert source.read_bytes()  # source still readable
            for plate_id, original in originals.items():
                assert _gcode(source, plate_id) == original
        finally:
            source.unlink(missing_ok=True)
            for path in results:
                path.unlink(missing_ok=True)

    def test_zero_produces_no_temp_file(self, monkeypatch):
        source = _make_3mf({1: "G29.1 Z0.020\n"})
        original = source.read_bytes()

        def fail(*_args, **_kwargs):
            raise AssertionError("temp file created")

        monkeypatch.setattr(tempfile, "NamedTemporaryFile", fail)
        try:
            assert _rewrite(source, 1, None, None, z_offset_correction=0) is None
            assert _rewrite(source, 1, "", "", z_offset_correction=0.0) is None
            assert _rewrite(source, 1, None, None, z_offset_correction=0.0004) is None
            assert source.read_bytes() == original
        finally:
            source.unlink(missing_ok=True)

    def test_injection_runs_before_correction_in_one_rewrite(self):
        gcode = (
            "; MACHINE_START_GCODE_BEGIN\n"
            "G28\n"
            "G29.1 Z0.020 ; sliced\n"
            ";===== nozzle load line ===============================\n"
            "; MACHINE_START_GCODE_END\n"
            "G1 X10\n"
        )
        source = _make_3mf({1: gcode}, with_md5=False)
        result = None
        try:
            result = _rewrite(
                source,
                1,
                "G29.1 Z0.100 ; from snippet",
                None,
                z_offset_correction=-0.040,
            )
            assert result is not None
            rewritten = _gcode(result)
            assert "G29.1 Z-0.020 ; sliced" in rewritten
            assert "G29.1 Z0.060 ; from snippet" in rewritten
            assert "G29.1 Z0.100" not in rewritten
            assert "G29.1 Z0.020" not in rewritten
            assert rewritten.index("G29.1 Z0.060 ; from snippet") < rewritten.index("; MACHINE_START_GCODE_END")
            assert _gcode(source) == gcode
        finally:
            source.unlink(missing_ok=True)
            if result:
                result.unlink(missing_ok=True)

    def test_zero_correction_still_injects_without_shifting(self):
        gcode = "G29.1 Z0.020 ; sliced\n; MACHINE_START_GCODE_END\n"
        source = _make_3mf({1: gcode}, with_md5=False)
        result = None
        try:
            result = _rewrite(source, 1, "; START", None, z_offset_correction=0)
            assert result is not None
            rewritten = _gcode(result)
            assert "G29.1 Z0.020 ; sliced" in rewritten
            assert "; START\n" in rewritten
        finally:
            source.unlink(missing_ok=True)
            if result:
                result.unlink(missing_ok=True)


class TestZOffsetSchema:
    def test_rounds_to_three_decimals_and_rejects_past_a_tenth(self):
        assert PrinterUpdate(z_offset_correction=0.013).z_offset_correction == 0.013
        assert PrinterUpdate(z_offset_correction=0.0136).z_offset_correction == 0.014
        assert PrinterUpdate(z_offset_correction=0.1).z_offset_correction == 0.1
        assert PrinterUpdate(z_offset_correction=-0.1).z_offset_correction == -0.1
        assert PrinterUpdate(z_offset_correction=0).z_offset_correction == 0.0
        assert PrinterUpdate(z_offset_correction=None).z_offset_correction is None
        assert PrinterUpdate(z_offset_correction="").z_offset_correction is None
        assert PrinterUpdate(z_offset_correction=0.1004).z_offset_correction == 0.1
        assert "z_offset_correction" not in PrinterUpdate().model_dump(exclude_unset=True)
        explicit = PrinterUpdate(z_offset_correction=0).model_dump(exclude_unset=True)
        assert explicit["z_offset_correction"] == 0.0
        with pytest.raises(ValidationError):
            PrinterUpdate(z_offset_correction=0.1006)
        with pytest.raises(ValidationError):
            PrinterUpdate(z_offset_correction=-0.101)
        with pytest.raises(ValidationError):
            PrinterUpdate(z_offset_correction=0.2)
