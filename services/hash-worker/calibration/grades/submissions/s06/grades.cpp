// CS101 Assignment 2: grade statistics
// Fill in the five functions marked TODO. Do not change main().

#include <iostream>
#include <string>
#include <vector>
#include <iomanip>
#include <algorithm>

struct Student {
    std::string name;
    int score;
};

std::vector<int> scoresOf(const std::vector<Student>& students) {
    std::vector<int> out(students.size());
    for (size_t k = 0; k < students.size(); ++k) out[k] = students[k].score;
    return out;
}

double average(const std::vector<Student>& students) {
    std::vector<int> s = scoresOf(students);
    if (s.empty()) return 0;
    double acc = 0;
    for (int x : s) acc += x;
    return acc / s.size();
}

int bestIndex(const std::vector<Student>& students) {
    std::vector<int> s = scoresOf(students);
    return std::max_element(s.begin(), s.end()) - s.begin();
}

int worstIndex(const std::vector<Student>& students) {
    std::vector<int> s = scoresOf(students);
    return std::min_element(s.begin(), s.end()) - s.begin();
}

double median(const std::vector<Student>& students) {
    std::vector<int> s = scoresOf(students);
    std::sort(s.begin(), s.end());
    size_t half = s.size() / 2;
    if (s.size() % 2 == 0) return (s[half - 1] + s[half]) / 2.0;
    return s[half];
}

char letterGrade(int score) {
    if (score >= 90) return 'A';
    if (score >= 80) return 'B';
    if (score >= 70) return 'C';
    if (score >= 60) return 'D';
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
