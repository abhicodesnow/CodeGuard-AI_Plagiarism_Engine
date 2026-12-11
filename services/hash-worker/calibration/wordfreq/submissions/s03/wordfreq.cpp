#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#define MAX_WORDS 10000
#define MAX_LEN 64

struct WordCount {
    char text[MAX_LEN];
    int count;
};

static WordCount table[MAX_WORDS];
static int used = 0;

static void addWord(const char* w) {
    for (int i = 0; i < used; i++) {
        if (strcmp(table[i].text, w) == 0) {
            table[i].count++;
            return;
        }
    }
    if (used < MAX_WORDS) {
        strncpy(table[used].text, w, MAX_LEN - 1);
        table[used].text[MAX_LEN - 1] = '\0';
        table[used].count = 1;
        used++;
    }
}

static int compareCounts(const void* a, const void* b) {
    const WordCount* x = (const WordCount*)a;
    const WordCount* y = (const WordCount*)b;
    if (x->count != y->count) return y->count - x->count;
    return strcmp(x->text, y->text);
}

int main(int argc, char* argv[]) {
    int top = 10;
    if (argc >= 2) top = atoi(argv[1]);
    if (top <= 0) top = 10;

    char buf[MAX_LEN];
    int len = 0;
    int c;
    while ((c = getchar()) != EOF) {
        if (isalpha(c)) {
            if (len < MAX_LEN - 1) buf[len++] = (char)tolower(c);
        } else if (len > 0) {
            buf[len] = '\0';
            addWord(buf);
            len = 0;
        }
    }
    if (len > 0) {
        buf[len] = '\0';
        addWord(buf);
    }

    qsort(table, used, sizeof(WordCount), compareCounts);
    for (int i = 0; i < used && i < top; i++) {
        printf("%s %d\n", table[i].text, table[i].count);
    }
    return 0;
}
