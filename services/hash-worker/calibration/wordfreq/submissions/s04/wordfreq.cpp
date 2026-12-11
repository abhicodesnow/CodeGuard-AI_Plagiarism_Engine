#include <algorithm>
#include <cctype>
#include <functional>
#include <iostream>
#include <map>
#include <sstream>
#include <string>

// letters only, lower case ("Don't!" -> "dont")
static std::string normalise(std::string token) {
    token.erase(std::remove_if(token.begin(), token.end(),
                               [](unsigned char ch) { return !std::isalpha(ch); }),
                token.end());
    std::transform(token.begin(), token.end(), token.begin(),
                   [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
    return token;
}

int main(int argc, char* argv[]) {
    unsigned int howMany = 10;
    if (argc > 1) {
        std::istringstream arg(argv[1]);
        arg >> howMany;
    }

    std::map<std::string, int> tally;
    std::string line, raw;
    while (std::getline(std::cin, line)) {
        std::istringstream words(line);
        while (words >> raw) {
            std::string w = normalise(raw);
            if (!w.empty()) {
                tally[w] += 1;
            }
        }
    }

    // count (highest first) -> word; equal counts keep the map's alphabetical order
    std::multimap<int, std::string, std::greater<int>> byCount;
    for (const auto& entry : tally) {
        byCount.insert({entry.second, entry.first});
    }

    unsigned int printed = 0;
    for (auto it = byCount.begin(); it != byCount.end() && printed < howMany; ++it, ++printed) {
        std::cout << it->second << " " << it->first << std::endl;
    }
    return 0;
}
