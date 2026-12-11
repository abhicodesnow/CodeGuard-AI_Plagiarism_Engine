#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <iostream>
#include <map>
#include <string>
#include <utility>
#include <vector>

using namespace std;

typedef pair<int, string> Item;   // (-count, word): ascending order is the order to print

int main(int argc, char* argv[]) {
    int n = 10;
    if (argc > 1) n = atoi(argv[1]);

    map<string, int> seen;
    string cur;
    int ch;
    while ((ch = cin.get()) != EOF) {
        if (isalpha(ch)) {
            cur += (char)tolower(ch);
            continue;
        }
        if (cur.size() > 0) {
            seen[cur] = seen[cur] + 1;
            cur = "";
        }
    }
    if (cur.size() > 0) seen[cur]++;

    vector<Item> items;
    for (map<string, int>::iterator it = seen.begin(); it != seen.end(); ++it) {
        items.push_back(Item(-it->second, it->first));
    }
    int k = min(n, (int)items.size());
    partial_sort(items.begin(), items.begin() + k, items.end());
    for (int i = 0; i < k; i++) {
        cout << items[i].second << " " << -items[i].first << endl;
    }
    return 0;
}
