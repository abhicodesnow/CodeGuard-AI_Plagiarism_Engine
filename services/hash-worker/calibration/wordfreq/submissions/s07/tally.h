#pragma once
#include <map>
#include <string>
#include <vector>

class Tally {
public:
    void feed(const std::string& text);
    std::vector<std::pair<std::string, int>> best(std::size_t limit) const;

private:
    struct MoreFrequent {
        bool operator()(const std::pair<std::string, int>& x,
                        const std::pair<std::string, int>& y) const {
            return x.second > y.second;
        }
    };

    void commit(std::string& token);

    std::map<std::string, int> table_;
};
