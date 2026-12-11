#include <cctype>
#include <iostream>
#include <queue>
#include <string>
#include <unordered_map>
#include <vector>

struct Entry {
    std::string word;
    int count;
};

// Orders the heap so its top is the weakest of the entries kept.
struct Worse {
    bool operator()(const Entry& a, const Entry& b) const {
        if (a.count != b.count) return a.count > b.count;
        return a.word < b.word;
    }
};

int main(int argc, char** argv) {
    int limit = argc > 1 ? std::stoi(argv[1]) : 10;
    std::unordered_map<std::string, int> freq;
    std::string line;
    while (std::getline(std::cin, line)) {
        std::string current;
        for (char ch : line) {
            if (isalpha((unsigned char)ch)) {
                current.push_back(tolower((unsigned char)ch));
            } else {
                if (!current.empty()) ++freq[current];
                current.clear();
            }
        }
        if (!current.empty()) ++freq[current];
    }

    std::priority_queue<Entry, std::vector<Entry>, Worse> heap;
    for (const auto& kv : freq) {
        heap.push({kv.first, kv.second});
        if ((int)heap.size() > limit) heap.pop();
    }
    std::vector<Entry> best;
    while (!heap.empty()) {
        best.push_back(heap.top());
        heap.pop();
    }
    for (int i = (int)best.size() - 1; i >= 0; --i) {
        std::cout << best[i].word << ' ' << best[i].count << '\n';
    }
}
