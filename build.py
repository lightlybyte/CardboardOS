
"""
CardboardOS Build System
Full + incremental builds
"""

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

SRC = ROOT / "src"
NEEDED = ROOT / "needed"
BUILD = ROOT / "build"

KERNEL_SRC = SRC / "kmain.c"
LINKER_SCRIPT = SRC / "linker.ld"
LIMINE_CONF = NEEDED / "limine.conf"

KERNEL = BUILD / "cardboard-kernel"
OBJECT = BUILD / "kmain.o"
STATE = BUILD / "build-state.json"

ISO_ROOT = BUILD / "iso"
ISO_FILE = BUILD / "cardboardos.iso"

BOOT_FILES = {
    "BOOTX64.EFI": NEEDED / "BOOTX64.EFI",
    "limine-bios-cd.bin": NEEDED / "limine-bios-cd.bin",
    "limine-bios.sys": NEEDED / "limine-bios.sys",
    "limine-uefi-cd.bin": NEEDED / "limine-uefi-cd.bin",
}

CFLAGS = [
    "-std=gnu11",
    "-O2",
    "-Wall",
    "-Wextra",
    "-ffreestanding",
    "-fno-stack-protector",
    "-fno-stack-check",
    "-fno-pic",
    "-fno-pie",
    "-fno-asynchronous-unwind-tables",
    "-fno-unwind-tables",
    "-m64",
    "-march=x86-64",
    "-mno-red-zone",
    "-mcmodel=kernel",
    "-mgeneral-regs-only",
    "-I", str(SRC),
]

LDFLAGS = [
    "-m", "elf_x86_64",
    "-nostdlib",
    "-z", "max-page-size=0x1000",
    "--build-id=none",
    "-T", str(LINKER_SCRIPT),
]


class BuildError(Exception):
    pass


def log(message):
    print(f"[CardboardOS] {message}")


def fail(message):
    raise BuildError(message)


def find_tool(env_name, default):
    configured = os.environ.get(env_name)

    if configured:
        path = shutil.which(configured)
        if path:
            return path

        candidate = Path(configured)
        if candidate.is_file():
            return str(candidate.resolve())

        fail(f"{env_name} points to a missing tool: {configured}")

    path = shutil.which(default)

    if not path:
        fail(f"Required tool not found: {default}")

    return path


def run(command, cwd=ROOT):
    log("$ " + subprocess.list2cmdline([str(x) for x in command]))

    try:
        result = subprocess.run(
            [str(x) for x in command],
            cwd=cwd,
            check=False
        )
    except OSError as exc:
        fail(f"Could not execute command: {exc}")

    if result.returncode != 0:
        fail(f"Command failed with exit code {result.returncode}")


def digest_file(path):
    h = hashlib.sha256()

    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)

    return h.hexdigest()


def digest_data(data):
    return hashlib.sha256(data).hexdigest()


def load_state():
    if not STATE.exists():
        return {}

    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log("Build state is invalid; rebuilding.")
        return {}


def save_state(state):
    BUILD.mkdir(parents=True, exist_ok=True)
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(state, indent=2),
        encoding="utf-8"
    )
    temporary.replace(STATE)


def fingerprint(paths, extra=""):
    h = hashlib.sha256()
    h.update(extra.encode())

    for path in paths:
        path = Path(path)

        if not path.is_file():
            fail(f"Required file missing: {path}")

        h.update(str(path.relative_to(ROOT)).encode())
        h.update(digest_file(path).encode())

    return h.hexdigest()


def validate_elf(path):
    if not path.is_file():
        fail("Kernel ELF was not created.")

    with open(path, "rb") as f:
        header = f.read(64)

    if len(header) < 64:
        fail("Kernel ELF header is incomplete.")

    if header[:4] != b"\x7fELF":
        fail("Output is not an ELF executable.")

    if header[4] != 2:
        fail("Kernel is not ELF64.")

    if header[5] != 1:
        fail("Kernel is not little-endian ELF.")

    machine = struct.unpack_from("<H", header, 18)[0]

    if machine != 62:
        fail(f"Wrong ELF machine type: {machine}; expected x86-64 (62).")

    elf_type = struct.unpack_from("<H", header, 16)[0]

    if elf_type != 2:
        fail("Kernel must be an ELF executable (ET_EXEC).")

    entry = struct.unpack_from("<Q", header, 24)[0]

    if entry == 0:
        fail("Kernel ELF has a zero entry point.")

    log(f"ELF validated: x86-64, entry 0x{entry:016x}")


def compile_kernel(cc, ld, state, force=False):
    BUILD.mkdir(parents=True, exist_ok=True)

    if not KERNEL_SRC.is_file():
        fail(f"Missing source: {KERNEL_SRC}")

    if not LINKER_SCRIPT.is_file():
        fail(f"Missing linker script: {LINKER_SCRIPT}")

    compiler_version = subprocess.run(
        [cc, "--version"],
        capture_output=True,
        text=True
    ).stdout.splitlines()

    compiler_id = compiler_version[0] if compiler_version else cc

    source_hash = fingerprint(
        [KERNEL_SRC],
        extra=compiler_id + repr(CFLAGS)
    )

    if force or not OBJECT.exists() or state.get("object") != source_hash:
        log("Compiling kmain.c...")
        run([cc, *CFLAGS, "-c", KERNEL_SRC, "-o", OBJECT])
        state["object"] = source_hash
        state.pop("kernel", None)
    else:
        log("kmain.o is up to date.")

    linker_version = subprocess.run(
        [ld, "--version"],
        capture_output=True,
        text=True
    ).stdout.splitlines()

    linker_id = linker_version[0] if linker_version else ld

    link_hash = fingerprint(
        [OBJECT, LINKER_SCRIPT],
        extra=linker_id + repr(LDFLAGS)
    )

    if force or not KERNEL.exists() or state.get("kernel") != link_hash:
        log("Linking kernel...")
        run([ld, *LDFLAGS, OBJECT, "-o", KERNEL])
        state["kernel"] = link_hash
    else:
        log("Kernel ELF is up to date.")

    validate_elf(KERNEL)
    save_state(state)


def copy_file(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def prepare_iso_root():
    log("Preparing ISO directory...")

    if ISO_ROOT.exists():
        shutil.rmtree(ISO_ROOT)

    boot = ISO_ROOT / "boot" / "limine"

    boot.mkdir(parents=True)
    (ISO_ROOT / "EFI" / "BOOT").mkdir(parents=True)

    copy_file(KERNEL, ISO_ROOT / "boot" / "cardboard-kernel")

    copy_file(
        LIMINE_CONF,
        boot / "limine.conf"
    )

    copy_file(
        BOOT_FILES["BOOTX64.EFI"],
        ISO_ROOT / "EFI" / "BOOT" / "BOOTX64.EFI"
    )

    copy_file(
        BOOT_FILES["limine-bios-cd.bin"],
        boot / "limine-bios-cd.bin"
    )

    copy_file(
        BOOT_FILES["limine-bios.sys"],
        boot / "limine-bios.sys"
    )

    copy_file(
        BOOT_FILES["limine-uefi-cd.bin"],
        boot / "limine-uefi-cd.bin"
    )


def build_iso(xorriso, limine):
    required = [
        KERNEL,
        LIMINE_CONF,
        *BOOT_FILES.values()
    ]

    missing = [str(p) for p in required if not p.is_file()]

    if missing:
        fail(
            "Cannot create hybrid ISO. Missing files:\n  "
            + "\n  ".join(missing)
        )

    prepare_iso_root()

    if ISO_FILE.exists():
        ISO_FILE.unlink()

    log("Creating hybrid BIOS/UEFI ISO...")

    run([
        xorriso,
        "-as", "mkisofs",
        "-R", "-r", "-J",
        "-b", "boot/limine/limine-bios-cd.bin",
        "-no-emul-boot",
        "-boot-load-size", "4",
        "-boot-info-table",
        "-hfsplus",
        "-apm-block-size", "2048",
        "--efi-boot", "boot/limine/limine-uefi-cd.bin",
        "-efi-boot-part",
        "-efi-boot-image",
        "--protective-msdos-label",
        ISO_ROOT,
        "-o", ISO_FILE
    ])

    log("Installing Limine BIOS boot stages...")
    run([limine, "bios-install", ISO_FILE])

    log(f"ISO created: {ISO_FILE}")


def clean():
    if BUILD.exists():
        shutil.rmtree(BUILD)

    log("Build directory cleaned.")


def main():
    parser = argparse.ArgumentParser(
        description="CardboardOS build system"
    )

    mode = parser.add_mutually_exclusive_group()

    mode.add_argument(
        "--full",
        action="store_true",
        help="Force a complete rebuild"
    )

    mode.add_argument(
        "--incremental",
        action="store_true",
        help="Build only changed components"
    )

    mode.add_argument(
        "--kernel-only",
        action="store_true",
        help="Compile and link without creating an ISO"
    )

    mode.add_argument(
        "--iso-only",
        action="store_true",
        help="Create ISO from an existing kernel"
    )

    parser.add_argument(
        "--clean",
        action="store_true",
        help="Remove generated build files and exit"
    )

    args = parser.parse_args()

    try:
        if args.clean:
            clean()
            return 0

        state = load_state()

        cc = find_tool("CC", "x86_64-elf-gcc")
        ld = find_tool("LD", "x86_64-elf-ld")

        if not args.iso_only:
            compile_kernel(
                cc,
                ld,
                state,
                force=args.full
            )
        elif not KERNEL.exists():
            fail("No existing kernel. Run a normal build first.")

        if args.kernel_only:
            log("Kernel build successful.")
            return 0

        xorriso = find_tool("XORRISO", "xorriso")

        limine = find_tool("LIMINE", "limine")

        build_iso(xorriso, limine)

        log("Build successful.")
        return 0

    except BuildError as exc:
        print(f"\nBUILD ERROR: {exc}", file=sys.stderr)
        return 1

    except KeyboardInterrupt:
        print("\nBuild interrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
