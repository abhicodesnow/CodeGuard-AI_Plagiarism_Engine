#include "tally.h"
#include <algorithm>
#include <cctype>

void Tally::feed(const std::string& text) {
    std::string token;
    for (char c : text) {
        if (std::isalpha(static_cast<unsigned char>(c))) {
            token.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
        } else {
            commit(token);
        }
    }
    commit(token);
}

std::vector<std::pair<std::string, int>> Tally::best(std::size_t limit) const {
    std::vector<std::pair<std::string, int>> out(table_.begin(), table_.end());
    std::stable_sort(out.begin(), out.end(), MoreFrequent());
    if (out.size() > limit) {
        out.erase(out.begin() + limit, out.end());
    }
    return out;
}

void Tally::commit(std::string& token) {
    if (!token.empty()) {
        ++table_[token];
        token.clear();
    }
}
