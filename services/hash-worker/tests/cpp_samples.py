"""Small C++ classes for the unit tests: who copied from whom is known.

``CLASS``: alice and bob (bob copied alice, renamed everything and split it
into two files), carol worked alone. alice also handed in an old copy of her
own file. ``STARTER_CLASS``: dave and erin both kept the given starter code and
wrote the rest themselves; frank threw the starter code away.
"""

from __future__ import annotations

ALICE = """\
#include <iostream>
#include <vector>
using namespace std;

int sum_of_squares(const vector<int>& values) {
    int total = 0;
    for (size_t i = 0; i < values.size(); ++i) {
        total += values[i] * values[i];
    }
    return total;
}

int count_above(const vector<int>& values, int limit) {
    int count = 0;
    for (int v : values) {
        if (v > limit) {
            count++;
        }
    }
    return count;
}

double average(const vector<int>& values) {
    if (values.empty()) {
        return 0.0;
    }
    long sum = 0;
    for (int v : values) {
        sum += v;
    }
    return static_cast<double>(sum) / values.size();
}

int main() {
    vector<int> data;
    int x;
    while (cin >> x) {
        data.push_back(x);
    }
    cout << sum_of_squares(data) << " " << count_above(data, 10) << " " << average(data) << endl;
    return 0;
}
"""

BOB_STATS = """\
#pragma once
#include <vector>
using namespace std;

// my own statistics helpers
int squares(const vector<int>& nums) {
    int acc = 0;
    for (size_t k = 0; k < nums.size(); ++k) {
        acc += nums[k] * nums[k];
    }
    return acc;
}

int above(const vector<int>& nums, int bound) {
    int n = 0;
    for (int e : nums) {
        if (e > bound) {
            n++;
        }
    }
    return n;
}

double mean(const vector<int>& nums) {
    if (nums.empty()) {
        return 0.0;
    }
    long s = 0;
    for (int e : nums) {
        s += e;
    }
    return static_cast<double>(s) / nums.size();
}
"""

BOB_MAIN = """\
#include <iostream>
#include "stats.h"

int main() {
    vector<int> input;
    int value;
    while (cin >> value) {
        input.push_back(value);
    }
    cout << squares(input) << " " << above(input, 10) << " " << mean(input) << endl;
    return 0;
}
"""

CAROL = """\
#include <iostream>
#include <string>
#include <algorithm>
using namespace std;

bool is_palindrome(const string& word) {
    string reversed = word;
    reverse(reversed.begin(), reversed.end());
    return reversed == word;
}

string longest_word(const string& line) {
    string best, current;
    for (char c : line + " ") {
        if (c == ' ') {
            if (current.size() > best.size()) best = current;
            current.clear();
        } else {
            current += c;
        }
    }
    return best;
}

int main() {
    string line;
    int palindromes = 0;
    while (getline(cin, line)) {
        if (is_palindrome(line)) palindromes++;
        cout << longest_word(line) << "\\n";
    }
    cout << palindromes << endl;
    return 0;
}
"""

CLASS = {
    "alice/main.cpp": ALICE,
    "alice/main_old.cpp": ALICE,
    "bob/main.cpp": BOB_MAIN,
    "bob/stats.h": BOB_STATS,
    "carol/main.cpp": CAROL,
}

STARTER = """\
#include <cstdio>
#include <cstdlib>
#include <cstring>

struct Table {
    int rows;
    int cols;
    double cells[64][8];
};

void print_table(const Table* t, const char* title) {
    printf("== %s ==\\n", title);
    for (int r = 0; r < t->rows; r++) {
        for (int c = 0; c < t->cols; c++) {
            printf("%8.2f ", t->cells[r][c]);
        }
        printf("\\n");
    }
}

int read_table(Table* t, FILE* in) {
    if (fscanf(in, "%d %d", &t->rows, &t->cols) != 2) {
        return -1;
    }
    if (t->rows > 64 || t->cols > 8) {
        return -2;
    }
    for (int r = 0; r < t->rows; r++) {
        for (int c = 0; c < t->cols; c++) {
            if (fscanf(in, "%lf", &t->cells[r][c]) != 1) {
                return -3;
            }
        }
    }
    return 0;
}
"""

DAVE_OWN = """
// TODO(student): column sums
void column_sums(const Table* t, double* out) {
    for (int c = 0; c < t->cols; c++) {
        out[c] = 0;
        for (int r = 0; r < t->rows; r++) out[c] += t->cells[r][c];
    }
}

int main() {
    Table t;
    if (read_table(&t, stdin) != 0) return 1;
    double sums[8];
    column_sums(&t, sums);
    print_table(&t, "input");
    for (int c = 0; c < t.cols; c++) printf("%f\\n", sums[c]);
    return 0;
}
"""

ERIN_OWN = """
// TODO(student): column sums
static double total_of(const Table& t, int column) {
    double s = 0.0;
    int r = t.rows;
    while (r-- > 0) {
        s = s + t.cells[r][column];
    }
    return s;
}

int main(int argc, char** argv) {
    FILE* in = argc > 1 ? fopen(argv[1], "r") : stdin;
    Table table;
    int status = read_table(&table, in);
    if (status) {
        fprintf(stderr, "bad input (%d)\\n", status);
        return status;
    }
    print_table(&table, argc > 1 ? argv[1] : "stdin");
    int col = 0;
    do {
        printf("column %d: %.3f\\n", col, total_of(table, col));
    } while (++col < table.cols);
}
"""

FRANK = """\
#include <iostream>
#include <vector>
#include <numeric>

int main() {
    int rows, cols;
    std::cin >> rows >> cols;
    std::vector<double> sums(cols, 0.0);
    for (int r = 0; r < rows; ++r)
        for (int c = 0; c < cols; ++c) {
            double v;
            std::cin >> v;
            sums[c] += v;
        }
    for (double s : sums) std::cout << s << '\\n';
}
"""

STARTER_CLASS = {
    "dave/table.cpp": STARTER + DAVE_OWN,
    "erin/table.cpp": STARTER + ERIN_OWN,
    "frank/table.cpp": FRANK,
}
