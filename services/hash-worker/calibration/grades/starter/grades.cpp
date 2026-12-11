// CS101 Assignment 2: grade statistics
// Fill in the five functions marked TODO. Do not change main().

#include <iostream>
#include <string>
#include <vector>
#include <iomanip>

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
