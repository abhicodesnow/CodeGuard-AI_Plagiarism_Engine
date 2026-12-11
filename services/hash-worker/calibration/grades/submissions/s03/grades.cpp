// Assignment 2 - grade stats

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

double average(const std::vector<Student>& students) {
    long sum = 0;
    for (const Student& s : students) sum += s.score;
    return students.empty() ? 0.0 : (double)sum / (double)students.size();
}

int bestIndex(const std::vector<Student>& students) {
    int idx = -1, top = -1;
    for (int i = 0; i < (int)students.size(); i++)
        if (students[i].score > top) { top = students[i].score; idx = i; }
    return idx;
}

int worstIndex(const std::vector<Student>& students) {
    int idx = -1, low = 101;
    for (int i = 0; i < (int)students.size(); i++)
        if (students[i].score < low) { low = students[i].score; idx = i; }
    return idx;
}

// Scores are 0..100, so count them instead of sorting.
double median(const std::vector<Student>& students) {
    int count[101] = {0};
    for (const Student& s : students) count[s.score]++;
    int n = students.size();
    int lowerRank = (n - 1) / 2, upperRank = n / 2;
    int lower = -1, upper = -1, seen = 0;
    for (int score = 0; score <= 100; score++) {
        seen += count[score];
        if (lower < 0 && seen > lowerRank) lower = score;
        if (upper < 0 && seen > upperRank) { upper = score; break; }
    }
    return (lower + upper) / 2.0;
}

char letterGrade(int score) {
    switch (score / 10) {
        case 10:
        case 9: return 'A';
        case 8: return 'B';
        case 7: return 'C';
        case 6: return 'D';
        default: return 'F';
    }
}
