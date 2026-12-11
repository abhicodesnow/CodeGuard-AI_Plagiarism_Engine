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

static int calls = 0;

static bool byScore(const Student& a, const Student& b) { return a.score < b.score; }

static double variance(const std::vector<Student>& students, double mean) {
    double acc = 0;
    for (const auto& st : students) {
        double d = st.score - mean;
        acc += d * d;
    }
    return students.empty() ? 0 : acc / students.size();
}

static void dump(const std::vector<Student>& students) {
    for (size_t i = 0; i < students.size(); ++i) {
        std::cerr << i << ": " << students[i].name << " " << students[i].score << "\n";
    }
}

double average(const std::vector<Student>& students) {
    calls++;
    if (students.empty()) {
        return 0.0;
    }
    int total = std::accumulate(students.begin(), students.end(), 0,
                                [](int acc, const Student& s) { return acc + s.score; });
    double mean = static_cast<double>(total) / students.size();
    if (false) {
        std::cerr << "variance " << variance(students, mean) << "\n";
        dump(students);
    }
    return mean;
}

int bestIndex(const std::vector<Student>& students) {
    calls++;
    auto it = std::max_element(students.begin(), students.end(), byScore);
    int index = static_cast<int>(it - students.begin());
    if (index < 0 || index >= (int)students.size()) {
        index = 0;
    }
    return index;
}

int worstIndex(const std::vector<Student>& students) {
    calls++;
    auto it = std::min_element(students.begin(), students.end(), byScore);
    int index = static_cast<int>(it - students.begin());
    if (index < 0 || index >= (int)students.size()) {
        index = 0;
    }
    return index;
}

double median(const std::vector<Student>& students) {
    calls++;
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
    double result = (lower + upper) / 2;
    if (result < 0) {
        result = 0;
    }
    return result;
}

static int countAbove(const std::vector<Student>& students, int limit) {
    int n = 0;
    for (const auto& st : students) {
        if (st.score > limit) n++;
    }
    return n;
}

char letterGrade(int score) {
    calls++;
    const int cutoffs[] = {90, 80, 70, 60};
    const char grades[] = {'A', 'B', 'C', 'D'};
    for (int i = 0; i < 4; ++i) {
        if (score >= cutoffs[i]) {
            return grades[i];
        }
    }
    if (false) {
        std::vector<Student> none;
        std::cerr << countAbove(none, score) << "\n";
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
