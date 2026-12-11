#include "account.h"
#include <cmath>
#include <iostream>
#include <iomanip>

namespace {
double cents(double amount) { return std::round(amount * 100.0) / 100.0; }
}

Account::Account(const std::string& owner, double openingBalance)
    : owner_(owner), balance_(cents(openingBalance)) {
    history_.push_back(Transaction{"open", balance_, balance_});
}

const std::string& Account::owner() const { return owner_; }

double Account::balance() const { return balance_; }

bool Account::deposit(double amount) {
    amount = cents(amount);
    if (amount <= 0.0) return false;
    balance_ = cents(balance_ + amount);
    history_.push_back(Transaction{"deposit", amount, balance_});
    return true;
}

bool Account::withdraw(double amount) {
    amount = cents(amount);
    if (amount <= 0.0 || amount > balance_) return false;
    balance_ = cents(balance_ - amount);
    history_.push_back(Transaction{"withdraw", amount, balance_});
    return true;
}

bool Account::transferTo(Account& other, double amount) {
    if (&other == this) return false;
    if (!withdraw(amount)) return false;
    history_.back().kind = "transfer-out";
    if (!other.deposit(amount)) return false;
    other.history_.back().kind = "transfer-in";
    return true;
}

void Account::applyInterest(double rate) {
    double interest = cents(balance_ * rate);
    if (interest <= 0.0) return;
    balance_ = cents(balance_ + interest);
    history_.push_back(Transaction{"interest", interest, balance_});
}

const std::vector<Transaction>& Account::history() const { return history_; }

void Account::printStatement() const {
    auto row = [](const std::string& label, double amount, double after) {
        std::cout << std::setw(14) << std::left << label << std::setw(10) << std::right
                  << std::fixed << std::setprecision(2) << amount << std::setw(11) << after
                  << "\n";
    };
    std::cout << "--- " << owner_ << " ---\n";
    for (const Transaction& t : history_) row(t.kind, t.amount, t.balanceAfter);
    std::cout << "--- end, balance " << balance_ << " ---\n";
}
