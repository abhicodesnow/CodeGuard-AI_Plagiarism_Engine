#include <iostream>
#include <string>
#include <vector>
#include <iomanip>
#include <algorithm>
#include <functional>

struct Student {
    std::string name;
    int score;
};

// TODO: return the average score (0 if there are no students)
double average(const std::vector<Student>& students);

// TODO: return the index of the student with the highest score
int bestIndex(const std::vector<Student>& students);

// TODO: return the index of the student with the lowest score
int worstIndex(const std::vector<Student>& students);

// TODO: return the median score
double median(const std::vector<Student>& students);

// TODO: return the letter grade for a score (A >= 90, B >= 80, C >= 70, D >= 60, else F)
char letterGrade(int score);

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

// Write your functions below.

double average(const std::vector<Student>& v) {
    if (v.size() == 0) return 0.0;
    int sum = 0;
    for (auto& s : v) sum += s.score;
    return sum * 1.0 / v.size();
}

int bestIndex(const std::vector<Student>& v) {
    int bestPos = 0, pos = 0;
    for (auto& s : v) {
        if (s.score > v[bestPos].score) bestPos = pos;
        ++pos;
    }
    return bestPos;
}

int worstIndex(const std::vector<Student>& v) {
    int worstPos = 0, pos = 0;
    for (auto& s : v) {
        if (s.score < v[worstPos].score) worstPos = pos;
        ++pos;
    }
    return worstPos;
}

double median(const std::vector<Student>& v) {
    std::vector<int> sorted;
    for (auto& s : v) sorted.push_back(s.score);
    std::sort(sorted.begin(), sorted.end(), std::greater<int>());  // order doesn't matter for the median
    int n = sorted.size();
    return n % 2 ? sorted[n / 2] : (sorted[n / 2] + sorted[n / 2 - 1]) / 2.0;
}

char letterGrade(int score) {
    return score >= 90 ? 'A' : score >= 80 ? 'B' : score >= 70 ? 'C' : score >= 60 ? 'D' : 'F';
}
