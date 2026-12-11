#include <algorithm>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <string>
#include <vector>

struct Student {
    std::string name;
    int score;
};

static bool byScore(const Student& a, const Student& b) { return a.score < b.score; }

double average(const std::vector<Student>& students) {
    if (students.empty()) {
        return 0.0;
    }
    int total = std::accumulate(students.begin(), students.end(), 0,
                                [](int acc, const Student& s) { return acc + s.score; });
    return static_cast<double>(total) / students.size();
}

int bestIndex(const std::vector<Student>& students) {
    auto it = std::max_element(students.begin(), students.end(), byScore);
    return static_cast<int>(it - students.begin());
}

int worstIndex(const std::vector<Student>& students) {
    auto it = std::min_element(students.begin(), students.end(), byScore);
    return static_cast<int>(it - students.begin());
}

// nth_element is O(n); for an even count the lower middle is the largest
// element left of the upper middle
double median(const std::vector<Student>& students) {
    std::vector<int> s;
    s.reserve(students.size());
    for (const auto& st : students) s.push_back(st.score);
    size_t mid = s.size() / 2;
    std::nth_element(s.begin(), s.begin() + mid, s.end());
    double upper = s[mid];
    if (s.size() % 2 != 0) {
        return upper;
    }
    double lower = *std::max_element(s.begin(), s.begin() + mid);
    return (lower + upper) / 2;
}

char letterGrade(int score) {
    const int cutoffs[] = {90, 80, 70, 60};
    const char grades[] = {'A', 'B', 'C', 'D'};
    for (int i = 0; i < 4; ++i) {
        if (score >= cutoffs[i]) {
            return grades[i];
        }
    }
    return 'F';
}

int main() {
    std::vector<Student> students;
    std::string name;
    int score;
    while (std::cin >> name >> score) {
        if (score < 0 || score > 100) {
            std::cerr << "skipping invalid score for " << name << "\n";
            continue;
        }
        students.push_back({name, score});
    }
    if (students.empty()) {
        std::cout << "no students\n";
        return 0;
    }

    std::cout << std::fixed << std::setprecision(2);
    std::cout << "students: " << students.size() << "\n";
    std::cout << "average:  " << average(students) << "\n";
    std::cout << "median:   " << median(students) << "\n";
    int b = bestIndex(students);
    int w = worstIndex(students);
    std::cout << "highest:  " << students[b].name << " (" << students[b].score << ")\n";
    std::cout << "lowest:   " << students[w].name << " (" << students[w].score << ")\n";

    int counts[5] = {0, 0, 0, 0, 0};
    const char letters[5] = {'A', 'B', 'C', 'D', 'F'};
    for (const Student& s : students) {
        char g = letterGrade(s.score);
        for (int i = 0; i < 5; i++) {
            if (letters[i] == g) counts[i]++;
        }
    }
    for (int i = 0; i < 5; i++) {
        std::cout << letters[i] << ": " << counts[i] << "\n";
    }
    return 0;
}
