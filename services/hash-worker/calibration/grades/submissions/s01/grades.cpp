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

double average(const std::vector<Student>& students) {
    if (students.empty()) return 0;
    double sum = 0;
    for (size_t i = 0; i < students.size(); i++) {
        sum += students[i].score;
    }
    return sum / students.size();
}

int bestIndex(const std::vector<Student>& students) {
    int best = 0;
    for (size_t i = 1; i < students.size(); i++) {
        if (students[i].score > students[best].score) {
            best = i;
        }
    }
    return best;
}

int worstIndex(const std::vector<Student>& students) {
    int worst = 0;
    for (size_t i = 1; i < students.size(); i++) {
        if (students[i].score < students[worst].score) {
            worst = i;
        }
    }
    return worst;
}

double median(const std::vector<Student>& students) {
    std::vector<int> scores;
    for (size_t i = 0; i < students.size(); i++) {
        scores.push_back(students[i].score);
    }
    std::sort(scores.begin(), scores.end());
    size_t n = scores.size();
    if (n % 2 == 1) {
        return scores[n / 2];
    }
    return (scores[n / 2 - 1] + scores[n / 2]) / 2.0;
}

char letterGrade(int score) {
    if (score >= 90) return 'A';
    else if (score >= 80) return 'B';
    else if (score >= 70) return 'C';
    else if (score >= 60) return 'D';
    else return 'F';
}
