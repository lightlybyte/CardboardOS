
/*
 * CardboardOS Kernel Linker Script
 * Architecture : x86_64
 * Format       : ELF64
 * Bootloader   : Limine
 */

OUTPUT_FORMAT(elf64-x86-64)
OUTPUT_ARCH(i386:x86-64)
ENTRY(kmain)

PHDRS
{
    requests PT_LOAD FLAGS(4); /* Read */
    text     PT_LOAD FLAGS(5); /* Read + Execute */
    rodata   PT_LOAD FLAGS(4); /* Read */
    data     PT_LOAD FLAGS(6); /* Read + Write */
}

SECTIONS
{
    /* Higher-half kernel base */
    . = 0xffffffff80000000;

    __kernel_start = .;

    /* Limine protocol requests */
    .limine_requests : ALIGN(8)
    {
        KEEP(*(.limine_requests_start))
        KEEP(*(.limine_requests))
        KEEP(*(.limine_requests_end))
    } :requests

    /* Executable code */
    . = ALIGN(4K);
    .text :
    {
        *(.text .text.*)
    } :text

    /* Read-only data */
    . = ALIGN(4K);
    .rodata :
    {
        *(.rodata .rodata.*)
    } :rodata

    /* Writable data */
    . = ALIGN(4K);
    .data :
    {
        *(.data .data.*)
    } :data

    /* Uninitialised data */
    .bss :
    {
        . = ALIGN(16);
        __bss_start = .;

        *(COMMON)
        *(.bss .bss.*)

        . = ALIGN(16);
        __bss_end = .;
    } :data

    . = ALIGN(4K);
    __kernel_end = .;

    /DISCARD/ :
    {
        *(.comment)
        *(.eh_frame*)
        *(.note .note.*)
    }
}
