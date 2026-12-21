#include <stddef.h>
#include <stdint.h>

#define COM1 0x3F8

static inline void outb(uint16_t p, uint8_t v)
{
    __asm__ volatile("outb %0, %1" ::"a"(v), "Nd"(p));
}

static inline uint8_t inb(uint16_t p)
{
    uint8_t v;
    __asm__ volatile("inb %1, %0" : "=a"(v) : "Nd"(p));
    return v;
}

/* ---- serial ---- */

static int uart_present(void)
{
    /* loopback test: write a byte, read it back */
    outb(COM1 + 4, 0x1E); /* loopback mode */
    outb(COM1 + 0, 0xAE);
    uint8_t r = inb(COM1 + 0);
    outb(COM1 + 4, 0x0B); /* back to normal */
    return r == 0xAE;
}

static void uart_init(void)
{
    outb(COM1 + 1, 0);    /* no interrupts */
    outb(COM1 + 3, 0x80); /* DLAB on */
    outb(COM1 + 0, 3);    /* 38400 baud */
    outb(COM1 + 1, 0);
    outb(COM1 + 3, 3);    /* 8N1, DLAB off */
    outb(COM1 + 2, 0xC7); /* FIFO */
    outb(COM1 + 4, 0x0B);
}

static void putc(char c)
{
    while (!(inb(COM1 + 5) & 0x20))
        ;
    outb(COM1, c);
}

static void puts(const char *s)
{
    while (*s)
        putc(*s++);
}

/* read one byte, or -1 if nothing ready */
static int getc(void)
{
    if (!(inb(COM1 + 5) & 0x01))
        return -1;
    return (int)inb(COM1 + 0);
}

/* ---- string helpers ---- */

static int eq(const char *a, const char *b)
{
    while (*a && *a == *b)
    {
        a++;
        b++;
    }
    return *a == *b;
}

/* command word is everything up to the first space */
static int cmd_is(const char *line, const char *word)
{
    while (*word && *line == *word)
    {
        line++;
        word++;
    }
    if (*word)
        return 0;
    return *line == 0 || *line == ' ' || *line == '\t';
}

static const char *args(const char *line)
{
    while (*line && *line != ' ' && *line != '\t')
        line++;
    while (*line == ' ' || *line == '\t')
        line++;
    return line;
}

/* ---- commands ---- */

static void do_reboot(void)
{
    /* 8042 keyboard controller reset line */
    outb(0x64, 0xFE);
    /* if that fails, try ACPI reset register (QEMU/Bochs) */
    outb(0xCF9, 0x06);
    /* nothing worked — at least stop cleanly */
    puts("reboot failed\n");
    __asm__ volatile("cli");
    for (;;)
        __asm__ volatile("hlt");
}

static void run(const char *line)
{
    if (cmd_is(line, "help"))
    {
        puts("help clear echo uname pwd ls reboot halt\n");
    }
    else if (cmd_is(line, "clear"))
    {
        for (int i = 0; i < 30; i++)
            putc('\n');
    }
    else if (cmd_is(line, "echo"))
    {
        puts(args(line));
        putc('\n');
    }
    else if (cmd_is(line, "uname"))
    {
        puts("CardboardOS x86_64\n");
    }
    else if (cmd_is(line, "pwd"))
    {
        puts("/\n");
    }
    else if (cmd_is(line, "ls"))
    {
        puts("no vfs yet\n");
    }
    else if (cmd_is(line, "reboot"))
    {
        do_reboot();
    }
    else if (cmd_is(line, "halt"))
    {
        puts("halted\n");
        __asm__ volatile("cli");
        for (;;)
            __asm__ volatile("hlt");
    }
    else if (*line)
    {
        puts("?\n");
    }
}

/* ---- shell ---- */

#define LINE_MAX 128

void kmain(void)
{
    if (!uart_present())
    {
        /* no COM1 — nothing we can do, spin */
        for (;;)
            __asm__ volatile("hlt");
    }
    uart_init();
    puts("CardboardOS v0.1\n");

    char buf[LINE_MAX];
    int n = 0;

    for (;;)
    {
        puts("cardboard:/# ");
        n = 0;
        for (;;)
        {
            int c = getc();
            if (c < 0)
                continue;
            if (c == '\r' || c == '\n')
            {
                putc('\n');
                buf[n] = 0;
                run(buf);
                break;
            }
            if (c == 0x7F || c == '\b')
            {
                if (n > 0)
                {
                    n--;
                    puts("\b \b");
                }
                continue;
            }
            if (n < LINE_MAX - 1)
            {
                buf[n++] = (char)c;
                putc((char)c);
            }
        }
    }
}