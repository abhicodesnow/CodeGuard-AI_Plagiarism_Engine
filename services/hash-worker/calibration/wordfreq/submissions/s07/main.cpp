#include <iostream>
#include <string>
#include "tally.h"

int main(int argc, char* argv[]) {
    std::size_t limit = (argc > 1) ? std::stoul(argv[1]) : 10;
    Tally tally;
    std::string line;
    while (std::getline(std::cin, line)) {
        tally.feed(line);
        tally.feed("\n");
    }
    for (const auto& [token, times] : tally.best(limit)) {
        std::cout << token << " " << times << "\n";
    }
    return 0;
}
