
from pathlib import Path
import argparse
import hashlib
import json
import shutil
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
NEEDED = ROOT / "needed"

BUILD = ROOT / "build"
INCLUDE = BUILD / "include"
ISO_ROOT = BUILD / "iso_root"

KERNEL = BUILD / "cardboard-kernel"
ISO = BUILD / "CardboardOS.iso"
STATE_FILE = BUILD / "build-state.json"

KERNEL_SRC = SRC / "kmain.c"
LINKER_SCRIPT = SRC / "linker.ld"

CFLAGS = [
    "-std=gnu11",
    "-O2",
    "-Wall",
    "-Wextra",
    "-ffreestanding",
    "-fno-builtin",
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
]

LDFLAGS = [
    "-m", "elf_x86_64",
    "-nostdlib",
    "-z", "max-page-size=0x1000",
    "--build-id=none",
    "-T", str(LINKER_SCRIPT),
]


# ==================================================
# UTILITIES
# ==================================================

def log(message):
    print(f"[CardboardOS] {message}")


def fail(message):
    print(f"\nBUILD ERROR: {message}")
    sys.exit(1)


def run(command, cwd=ROOT):
    command = [str(x) for x in command]

    print("\n[CardboardOS] $", subprocess.list2cmdline(command))

    try:
        subprocess.run(command, cwd=cwd, check=True)
    except subprocess.CalledProcessError as error:
        fail(f"Command failed with exit code {error.returncode}")
    except FileNotFoundError as error:
        fail(f"Executable not found: {error.filename}")


def find_tool(name):
    path = shutil.which(name)

    if not path:
        fail(f"Required tool not found: {name}")

    return Path(path).resolve()


def version(tool):
    try:
        result = subprocess.run(
            [str(tool), "--version"],
            capture_output=True,
            text=True,
            check=False
        )
        return result.stdout.strip() or result.stderr.strip()
    except Exception:
        return str(tool)


def sha256(path):
    digest = hashlib.sha256()

    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def fingerprint(paths, extra=None):
    digest = hashlib.sha256()

    for path in paths:
        path = Path(path)

        if not path.is_file():
            fail(f"Missing file: {path}")

        digest.update(str(path).encode())
        digest.update(sha256(path).encode())

    if extra is not None:
        digest.update(json.dumps(extra, sort_keys=True).encode())

    return digest.hexdigest()


def load_state():
    if not STATE_FILE.exists():
        return {}

    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}


def save_state(state):
    BUILD.mkdir(parents=True, exist_ok=True)

    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(state, indent=4),
        encoding="utf-8"
    )
    temporary.replace(STATE_FILE)


# ==================================================
# FREESTANDING HEADERS
# ==================================================

def create_headers():
    INCLUDE.mkdir(parents=True, exist_ok=True)

    (INCLUDE / "stdint.h").write_text(
        """#ifndef CARDBOARD_STDINT_H
#define CARDBOARD_STDINT_H

typedef signed char int8_t;
typedef unsigned char uint8_t;

typedef signed short int16_t;
typedef unsigned short uint16_t;

typedef signed int int32_t;
typedef unsigned int uint32_t;

typedef signed long long int64_t;
typedef unsigned long long uint64_t;

typedef signed long intptr_t;
typedef unsigned long uintptr_t;

#define INT8_MIN (-128)
#define INT8_MAX 127
#define UINT8_MAX 255U

#define INT16_MIN (-32768)
#define INT16_MAX 32767
#define UINT16_MAX 65535U

#define INT32_MIN (-2147483647 - 1)
#define INT32_MAX 2147483647
#define UINT32_MAX 4294967295U

#define INT64_MIN (-9223372036854775807LL - 1)
#define INT64_MAX 9223372036854775807LL
#define UINT64_MAX 18446744073709551615ULL

#define INTPTR_MAX 9223372036854775807L
#define UINTPTR_MAX 18446744073709551615UL

#endif
""",
        encoding="utf-8"
    )


# ==================================================
# ELF VALIDATION
# ==================================================

def validate_elf(path):
    if not path.is_file():
        fail("Kernel ELF was not generated.")

    data = path.read_bytes()

    if len(data) < 64:
        fail("Kernel ELF is too small.")

    if data[:4] != b"\x7fELF":
        fail("Invalid ELF signature.")

    if data[4] != 2:
        fail("Kernel is not ELF64.")

    if data[5] != 1:
        fail("Kernel is not little-endian.")

    elf_type = struct.unpack_from("<H", data, 16)[0]
    machine = struct.unpack_from("<H", data, 18)[0]
    entry = struct.unpack_from("<Q", data, 24)[0]

    if elf_type != 2:
        fail("Kernel is not ET_EXEC.")

    if machine != 62:
        fail("Kernel is not x86-64.")

    if entry == 0:
        fail("Kernel entry point is zero.")

    log(f"ELF validation passed: 0x{entry:016X}")


# ==================================================
# KERNEL BUILD
# ==================================================

def build_kernel(gcc, assembler, linker, state, force=False):
    for path in (KERNEL_SRC, LINKER_SCRIPT):
        if not path.is_file():
            fail(f"Missing source: {path}")

    create_headers()

    assembly = BUILD / "kmain.s"
    obj = BUILD / "kmain.o"

    flags = CFLAGS + ["-I", str(INCLUDE)]

    compile_hash = fingerprint(
        [KERNEL_SRC, INCLUDE / "stdint.h"],
        {
            "compiler": version(gcc),
            "flags": flags,
            "assembler": version(assembler),
        }
    )

    if (
        not force
        and state.get("compile") == compile_hash
        and assembly.exists()
        and obj.exists()
    ):
        log("Compilation is up to date.")
    else:
        log("Compiling C to assembly...")

        run([
            gcc,
            *flags,
            "-S",
            KERNEL_SRC,
            "-o",
            assembly,
        ])

        log("Assembling with x86_64-elf-as...")

        run([
            assembler,
            "--64",
            "-o",
            obj,
            assembly,
        ])

        state["compile"] = compile_hash
        save_state(state)

    link_hash = fingerprint(
        [obj, LINKER_SCRIPT],
        {
            "linker": version(linker),
            "flags": LDFLAGS,
        }
    )

    if (
        not force
        and state.get("link") == link_hash
        and KERNEL.exists()
    ):
        log("Kernel linking is up to date.")
    else:
        log("Linking kernel...")

        run([
            linker,
            *LDFLAGS,
            "-o",
            KERNEL,
            obj,
        ])

        state["link"] = link_hash
        save_state(state)

    validate_elf(KERNEL)
    log(f"Kernel ready: {KERNEL}")


# ==================================================
# ISO STAGING
# ==================================================

def stage_iso():
    files = {
        NEEDED / "BOOTX64.EFI":
            ISO_ROOT / "EFI" / "BOOT" / "BOOTX64.EFI",

        NEEDED / "limine.conf":
            ISO_ROOT / "boot" / "limine" / "limine.conf",

        NEEDED / "limine-bios.sys":
            ISO_ROOT / "boot" / "limine" / "limine-bios.sys",

        NEEDED / "limine-bios-cd.bin":
            ISO_ROOT / "boot" / "limine" / "limine-bios-cd.bin",

        NEEDED / "limine-uefi-cd.bin":
            ISO_ROOT / "boot" / "limine" / "limine-uefi-cd.bin",

        KERNEL:
            ISO_ROOT / "boot" / "cardboard-kernel",
    }

    for source in files:
        if not source.is_file():
            fail(f"Missing ISO input: {source}")

    if ISO_ROOT.exists():
        shutil.rmtree(ISO_ROOT)

    for source, destination in files.items():
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)

    log("ISO staging completed.")


# ==================================================
# ISO BUILD
# ==================================================

def build_iso(xorriso, limine, state, force=False):
    inputs = [
        NEEDED / "BOOTX64.EFI",
        NEEDED / "limine.conf",
        NEEDED / "limine-bios.sys",
        NEEDED / "limine-bios-cd.bin",
        NEEDED / "limine-uefi-cd.bin",
        KERNEL,
    ]

    iso_hash = fingerprint(
        inputs,
        {
            "xorriso": version(xorriso),
            "limine": version(limine),
        }
    )

    if (
        not force
        and state.get("iso") == iso_hash
        and ISO.exists()
    ):
        log("ISO is up to date.")
        return

    stage_iso()

    log("Creating hybrid BIOS/UEFI ISO...")

    if ISO.exists():
        ISO.unlink()

    # Use relative paths from BUILD to avoid Windows
    # absolute-path parsing problems in mkisofs mode.
    run([
        xorriso,
        "-as", "mkisofs",
        "-R",
        "-r",
        "-J",
        "-joliet-long",
        "-V", "CARDBOARDOS",
        "-b", "boot/limine/limine-bios-cd.bin",
        "-no-emul-boot",
        "-boot-load-size", "4",
        "-boot-info-table",
        "--efi-boot", "boot/limine/limine-uefi-cd.bin",
        "-efi-boot-part",
        "--efi-boot-image",
        "--protective-msdos-label",
        "-o", ISO.name,
        ISO_ROOT.name,
    ], cwd=BUILD)

    log("Installing Limine BIOS stages...")

    run([
        limine,
        "bios-install",
        ISO.name,
    ], cwd=BUILD)

    if not ISO.is_file():
        fail("ISO was not created.")

    state["iso"] = iso_hash
    save_state(state)

    log(f"ISO ready: {ISO}")


# ==================================================
# MAIN
# ==================================================

def main():
    parser = argparse.ArgumentParser(
        description="CardboardOS build system"
    )

    group = parser.add_mutually_exclusive_group()

    group.add_argument(
        "--full",
        action="store_true",
        help="Force complete rebuild."
    )

    group.add_argument(
        "--incremental",
        action="store_true",
        help="Build changed components only."
    )

    group.add_argument(
        "--kernel-only",
        action="store_true",
        help="Build kernel without ISO."
    )

    group.add_argument(
        "--iso-only",
        action="store_true",
        help="Rebuild ISO using existing kernel."
    )

    group.add_argument(
        "--clear",
        action="store_true",
        help="Delete the entire build directory."
    )

    args = parser.parse_args()

    if args.clear:
        if BUILD.exists():
            shutil.rmtree(BUILD)

        log("Build directory cleared.")
        return

    BUILD.mkdir(parents=True, exist_ok=True)

    state = load_state()

    gcc = find_tool("x86_64-elf-gcc")
    assembler = find_tool("x86_64-elf-as")
    linker = find_tool("x86_64-elf-ld")

    log(f"GCC: {gcc}")
    log(f"Assembler: {assembler}")
    log(f"Linker: {linker}")

    force = args.full

    if not args.iso_only:
        build_kernel(
            gcc,
            assembler,
            linker,
            state,
            force
        )

    if args.kernel_only:
        log("Kernel build completed.")
        return

    xorriso = find_tool("xorriso")
    limine = find_tool("limine")

    build_iso(
        xorriso,
        limine,
        state,
        force
    )

    log("Build completed successfully.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nBUILD INTERRUPTED.")
        sys.exit(130)
    except Exception as error:
        print(f"\nUNEXPECTED BUILD ERROR: {error}")
        sys.exit(1)
