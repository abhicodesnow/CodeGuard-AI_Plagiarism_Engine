// grades.cpp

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

/* average of all scores */
double average(const std::vector<Student>& students)
{
    if (students.empty())
        return 0;
    double total = 0;
    for (size_t k = 0; k < students.size(); k++)
        total += students[k].score;
    return total / students.size();
}

/* position of the top score */
int bestIndex(const std::vector<Student>& students)
{
    int top = 0;
    for (size_t k = 1; k < students.size(); k++)
        if (students[k].score > students[top].score)
            top = k;
    return top;
}

/* position of the bottom score */
int worstIndex(const std::vector<Student>& students)
{
    int bottom = 0;
    for (size_t k = 1; k < students.size(); k++)
        if (students[k].score < students[bottom].score)
            bottom = k;
    return bottom;
}

/* middle value of the sorted scores */
double median(const std::vector<Student>& students)
{
    std::vector<int> values;
    for (size_t k = 0; k < students.size(); k++)
        values.push_back(students[k].score);
    std::sort(values.begin(), values.end());
    size_t count = values.size();
    if (count % 2 == 1)
        return values[count / 2];
    return (values[count / 2 - 1] + values[count / 2]) / 2.0;
}

char letterGrade(int score)
{
    if (score >= 90) return 'A';
    else if (score >= 80) return 'B';
    else if (score >= 70) return 'C';
    else if (score >= 60) return 'D';
    else return 'F';
}
