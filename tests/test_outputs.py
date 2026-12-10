import csv
import zipfile

import docx
import openpyxl
import yaml

from epmbp.generate.pack import write_pack
from epmbp.model import AppModel
from epmbp.validate import validate


def test_epbcs_pack(epbcs, tmp_path):
    files = write_pack(epbcs, tmp_path / "pack")
    names = {f.relative_to(tmp_path / "pack").as_posix() for f in files}
    for expected in ["design.md", "design.docx", "app_model.yaml", "requirements_traceability.xlsx",
                     "open_questions.xlsx", "dimensions.xlsx", "security_matrix.xlsx", "sizing.md",
                     "validation_report.md", "epbcs/metadata/Account.csv", "epbcs/metadata/Entity.csv",
                     "epbcs/app_settings.md", "epbcs/forms_spec.xlsx"]:
        assert expected in names, expected
    with open(tmp_path / "pack" / "epbcs/metadata/Account.csv") as fh:
        head = next(csv.reader(fh))
    assert head[:4] == ["Account", "Parent", "Alias: Default", "Data Storage"]
    assert "Plan Type (PLN)" in head and "Aggregation (REP)" in head
    d = docx.Document(str(tmp_path / "pack" / "design.docx"))
    assert any("solution design" in p.text for p in d.paragraphs)
    wb = openpyxl.load_workbook(tmp_path / "pack" / "requirements_traceability.xlsx")
    assert wb.sheetnames == ["Requirements", "Decisions", "Facts", "Context sentences"]
    z = next(f for f in files if f.suffix == ".zip")
    assert "design.md" in zipfile.ZipFile(z).namelist()


def test_essbase_aso_pack(aso, tmp_path):
    files = write_pack(aso, tmp_path / "pack")
    names = {f.name for f in files}
    assert "create_app.msh" in names
    msh = (tmp_path / "pack" / "essbase/maxl/create_app.msh").read_text()
    assert "using aggregate_storage" in msh
    wb_path = next(f for f in files if f.name.endswith("_workbook.xlsx"))
    wb = openpyxl.load_workbook(wb_path)
    codes = [r[3] for r in wb["Dim.Account"].iter_rows(min_row=10, values_only=True) if r[1]]
    assert codes and not any("X" in (c or "") for c in codes)  # no dynamic calc codes in ASO
    assert not any((c or "").count("O") > 1 for c in codes)


def test_errors_skip_build_files(aso, tmp_path):
    model = aso.model.model_copy(deep=True)
    model.dim("Account").members.append(model.dim("Account").members[1].model_copy())  # duplicate member
    validate(model)
    assert any(f.code == "DUP-MEMBER" for f in model.errors())
    from epmbp.pipeline import RunResult

    files = write_pack(RunResult(model=model, design={}, questions=[], log=[]), tmp_path / "bad")
    assert (tmp_path / "bad" / "BUILD_FILES_SKIPPED.txt").exists()
    assert not any("essbase" in str(f) for f in files)


def test_model_round_trip(epbcs, tmp_path):
    write_pack(epbcs, tmp_path / "pack", zip_it=False)
    data = yaml.safe_load((tmp_path / "pack" / "app_model.yaml").read_text())
    data["dimensions"][2]["density"] = "dense"  # architect edits the model by hand
    m = AppModel.model_validate(data)
    validate(m)
    assert m.dimensions[2].density == "dense"
    assert len(m.decisions) == len(epbcs.model.decisions)
