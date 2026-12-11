#include <algorithm>
#include <cctype>
#include <iostream>
#include <map>
#include <string>
#include <vector>

class WordCounter {
public:
    void addText(const std::string& text) {
        std::string word;
        for (char c : text) {
            if (std::isalpha(static_cast<unsigned char>(c))) {
                word.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
            } else {
                flush(word);
            }
        }
        flush(word);
    }

    std::vector<std::pair<std::string, int>> top(std::size_t n) const {
        std::vector<std::pair<std::string, int>> result(counts_.begin(), counts_.end());
        std::stable_sort(result.begin(), result.end(), ByCountDesc());
        if (result.size() > n) {
            result.erase(result.begin() + n, result.end());
        }
        return result;
    }

private:
    struct ByCountDesc {
        bool operator()(const std::pair<std::string, int>& a,
                        const std::pair<std::string, int>& b) const {
            return a.second > b.second;
        }
    };

    void flush(std::string& word) {
        if (!word.empty()) {
            ++counts_[word];
            word.clear();
        }
    }

    std::map<std::string, int> counts_;
};

int main(int argc, char* argv[]) {
    std::size_t n = (argc > 1) ? std::stoul(argv[1]) : 10;
    WordCounter counter;
    std::string line;
    while (std::getline(std::cin, line)) {
        counter.addText(line);
        counter.addText("\n");
    }
    for (const auto& [word, count] : counter.top(n)) {
        std::cout << word << " " << count << "\n";
    }
    return 0;
}
