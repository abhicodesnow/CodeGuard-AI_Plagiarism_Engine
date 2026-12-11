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

double average(const std::vector<Student>& students) {
    double total = 0;
    int i = 0;
    while (i < (int)students.size()) {
        total = total + students[i].score;
        i++;
    }
    if (i == 0) {
        return 0;
    }
    return total / i;
}

int bestIndex(const std::vector<Student>& students) {
    int i = 1;
    int found = 0;
    while (i < (int)students.size()) {
        if (students[i].score > students[found].score)
            found = i;
        i++;
    }
    return found;
}

int worstIndex(const std::vector<Student>& students) {
    int i = 1;
    int found = 0;
    while (i < (int)students.size()) {
        if (students[i].score < students[found].score)
            found = i;
        i++;
    }
    return found;
}

double median(const std::vector<Student>& students) {
    int n = students.size();
    int* arr = new int[n];
    for (int i = 0; i < n; i++) arr[i] = students[i].score;
    // bubble sort
    bool swapped = true;
    while (swapped) {
        swapped = false;
        for (int j = 0; j + 1 < n; j++) {
            if (arr[j] > arr[j + 1]) {
                int tmp = arr[j];
                arr[j] = arr[j + 1];
                arr[j + 1] = tmp;
                swapped = true;
            }
        }
    }
    double result;
    if (n % 2 == 0) result = (arr[n / 2 - 1] + arr[n / 2]) / 2.0;
    else result = arr[n / 2];
    delete[] arr;
    return result;
}

char letterGrade(int score) {
    char g = 'F';
    if (score >= 60) g = 'D';
    if (score >= 70) g = 'C';
    if (score >= 80) g = 'B';
    if (score >= 90) g = 'A';
    return g;
}
