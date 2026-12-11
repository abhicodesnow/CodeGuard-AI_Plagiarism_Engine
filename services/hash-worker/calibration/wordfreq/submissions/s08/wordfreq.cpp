#include <algorithm>
#include <cctype>
#include <cstdio>
#include <iostream>
#include <map>
#include <string>
#include <vector>

using Counts = std::map<std::string, int>;

Counts tallyWords(std::istream& input) {
    Counts tally;
    std::string current;
    char ch;
    while (input.get(ch)) {
        if (std::isalpha(static_cast<unsigned char>(ch))) {
            current += static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
        } else if (!current.empty()) {
            tally[current]++;
            current.clear();
        }
    }
    if (!current.empty()) tally[current]++;
    return tally;
}

std::vector<std::pair<std::string, int>> rank(const Counts& tally, size_t limit) {
    std::vector<std::pair<std::string, int>> ranked(tally.begin(), tally.end());
    std::sort(ranked.begin(), ranked.end(), [](const auto& x, const auto& y) {
        if (x.second != y.second) return x.second > y.second;
        return x.first < y.first;
    });
    if (ranked.size() > limit) ranked.resize(limit);
    return ranked;
}

static size_t parseLimit(int argc, char** argv) {
    if (argc < 2) {
        return 10;
    }
    try {
        long value = std::stol(argv[1]);
        return value > 0 ? static_cast<size_t>(value) : 10;
    } catch (...) {
        std::fprintf(stderr, "bad number '%s', using 10\n", argv[1]);
        return 10;
    }
}

int main(int argc, char** argv) {
    size_t limit = parseLimit(argc, argv);
    Counts tally = tallyWords(std::cin);
    std::printf("%zu distinct words\n", tally.size());
    int place = 1;
    for (const auto& entry : rank(tally, limit)) {
        std::printf("%2d. %-20s %5d\n", place++, entry.first.c_str(), entry.second);
    }
    return 0;
}
