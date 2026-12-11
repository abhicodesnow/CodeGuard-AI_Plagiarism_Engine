// Prints the most frequent words of standard input: wordfreq [N]
#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <iostream>
#include <map>
#include <string>
#include <vector>

std::map<std::string, int> countWords(std::istream& in) {
    std::map<std::string, int> counts;
    std::string word;
    char c;
    while (in.get(c)) {
        if (std::isalpha(static_cast<unsigned char>(c))) {
            word += static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
        } else if (!word.empty()) {
            counts[word]++;
            word.clear();
        }
    }
    if (!word.empty()) counts[word]++;
    return counts;
}

std::vector<std::pair<std::string, int>> topWords(const std::map<std::string, int>& counts,
                                                  size_t n) {
    std::vector<std::pair<std::string, int>> items(counts.begin(), counts.end());
    std::sort(items.begin(), items.end(), [](const auto& a, const auto& b) {
        if (a.second != b.second) return a.second > b.second;
        return a.first < b.first;
    });
    if (items.size() > n) items.resize(n);
    return items;
}

int main(int argc, char* argv[]) {
    size_t n = 10;
    if (argc > 1) {
        int requested = std::atoi(argv[1]);
        if (requested > 0) n = requested;
    }
    std::map<std::string, int> counts = countWords(std::cin);
    for (const auto& item : topWords(counts, n)) {
        std::cout << item.first << " " << item.second << "\n";
    }
    return 0;
}
