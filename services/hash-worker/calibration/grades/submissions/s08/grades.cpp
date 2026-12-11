#include <iostream>
#include <string>
#include <vector>
#include <iomanip>

struct Student {
    std::string name;
    int score;
};

char letterGrade(int score) {
    char g = 'F';
    if (60 <= score) g = 'D';
    if (70 <= score) g = 'C';
    if (80 <= score) g = 'B';
    if (90 <= score) g = 'A';
    return g;
}

double median(const std::vector<Student>& students) {
    int n = students.size();
    int* arr = new int[n];
    for (int i = 0; i < n; ++i) arr[i] = students[i].score;
    bool swapped;
    do {
        swapped = false;
        for (int j = 0; j + 1 < n; ++j) {
            if (arr[j + 1] < arr[j]) {
                int tmp = arr[j];
                arr[j] = arr[j + 1];
                arr[j + 1] = tmp;
                swapped = true;
            }
        }
    } while (swapped);
    double result;
    if (n % 2 != 0) result = arr[n / 2];
    else result = (arr[n / 2 - 1] + arr[n / 2]) / 2.0;
    delete[] arr;
    return result;
}

int worstIndex(const std::vector<Student>& students) {
    int found = 0;
    for (int i = 1; i < (int)students.size(); ++i) {
        if (students[found].score > students[i].score)
            found = i;
    }
    return found;
}

int bestIndex(const std::vector<Student>& students) {
    int found = 0;
    for (int i = 1; i < (int)students.size(); ++i) {
        if (students[found].score < students[i].score)
            found = i;
    }
    return found;
}

double average(const std::vector<Student>& students) {
    double total = 0;
    int i;
    for (i = 0; i < (int)students.size(); ++i) {
        total = total + students[i].score;
    }
    if (i == 0) {
        return 0;
    }
    return total / i;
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
