# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Build the installable TouchWiz Access add-on."""

import re
from argparse import ArgumentParser
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po

SOURCE = Path(__file__).resolve().parent
PACKAGE_NAME = "touchwiz-access.nvda-addon"
_HELPER_MEMBER = "windows-ai/TouchWizAccess.WindowsAI.msix"
_VERSIONED_PACKAGE = re.compile(r"touchwiz-access-\d+\.\d+\.\d+\.nvda-addon")


def _checkHelper(helper: Path) -> None:
	with ZipFile(helper) as archive:
		if invalidMember := archive.testzip():
			raise ValueError(f"Invalid Windows AI helper member: {invalidMember}")
		manifest = ElementTree.fromstring(archive.read("AppxManifest.xml"))
		identity = manifest.find("{*}Identity")
		capabilities = manifest.find("{*}Capabilities")
		if (
			identity is None
			or identity.get("Name") != "TouchWizAccess.WindowsAI"
			or capabilities is None
			or not any(capability.get("Name") == "systemAIModels" for capability in capabilities)
		):
			raise ValueError("Expected a TouchWiz Windows AI MSIX with the systemAIModels capability")


def _writePackage(package: Path, helper: Path | None) -> None:
	with ZipFile(package, "w", compression=ZIP_DEFLATED) as archive:
		archive.write(SOURCE / "COPYING.txt", "COPYING.txt")
		archive.write(SOURCE / "manifest.ini", "manifest.ini")
		if helper is not None:
			archive.write(helper, _HELPER_MEMBER, compress_type=ZIP_STORED)
		for pattern in ("globalPlugins/**/*.py", "doc/*/*.html", "doc/*.css", "locale/*/manifest.ini"):
			for path in sorted(SOURCE.glob(pattern)):
				archive.write(path, path.relative_to(SOURCE).as_posix())
		for path in sorted(SOURCE.glob("locale/*/LC_MESSAGES/nvda.po")):
			with path.open("rb") as source:
				catalog = read_po(source, locale=path.parents[1].name, abort_invalid=True)
			compiled = BytesIO()
			write_mo(compiled, catalog)
			archive.writestr(path.relative_to(SOURCE).with_suffix(".mo").as_posix(), compiled.getvalue())


def build(outputDir: Path, helper: Path | None = None) -> Path:
	if helper is not None:
		_checkHelper(helper)
	outputDir.mkdir(parents=True, exist_ok=True)
	package = outputDir / PACKAGE_NAME
	with TemporaryDirectory(prefix=".touchwiz-access-", dir=outputDir) as stagingDir:
		staged = Path(stagingDir) / PACKAGE_NAME
		_writePackage(staged, helper)
		with ZipFile(staged) as archive:
			if invalidMember := archive.testzip():
				raise ValueError(f"Invalid package member: {invalidMember}")
		staged.replace(package)

	for oldPackage in outputDir.glob("touchwiz-access-*.nvda-addon"):
		if _VERSIONED_PACKAGE.fullmatch(oldPackage.name) and oldPackage.is_file():
			oldPackage.unlink(missing_ok=True)
	return package


if __name__ == "__main__":
	parser = ArgumentParser(description=__doc__)
	parser.add_argument("--output-dir", type=Path, default=SOURCE / "dist")
	parser.add_argument("--windows-ai-helper", type=Path, help="Include a built Windows AI helper MSIX")
	args = parser.parse_args()
	print(build(args.output_dir, args.windows_ai_helper))
