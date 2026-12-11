#include "account.h"
#include <iomanip>
#include <iostream>

// Account implementation

Account::Account(const std::string& owner, double openingBalance)
    : owner_(owner), balance_(openingBalance) {
    history_.push_back({"open", openingBalance, openingBalance});
}

bool Account::withdraw(double sum) {
    if (sum > balance_ || sum <= 0) {
        return false;
    }
    balance_ -= sum;
    history_.push_back({"withdraw", sum, balance_});
    return true;
}

bool Account::deposit(double sum) {
    if (sum <= 0) {
        return false;
    }
    balance_ += sum;
    history_.push_back({"deposit", sum, balance_});
    return true;
}

const std::string& Account::owner() const { return owner_; }

double Account::balance() const { return balance_; }

void Account::applyInterest(double pct) {
    if (pct <= 0) {
        return;
    }
    double added = balance_ * pct;
    balance_ += added;
    history_.push_back({"interest", added, balance_});
}

bool Account::transferTo(Account& target, double sum) {
    if (sum > balance_ || sum <= 0 || &target == this) {
        return false;
    }
    balance_ -= sum;
    history_.push_back({"transfer-out", sum, balance_});
    target.balance_ += sum;
    target.history_.push_back({"transfer-in", sum, target.balance_});
    return true;
}

void Account::printStatement() const {
    std::cout << "Statement for " << owner_ << "\n";
    std::cout << std::fixed << std::setprecision(2);
    for (const Transaction& entry : history_) {
        std::cout << "  " << std::left << std::setw(14) << entry.kind
                  << std::right << std::setw(10) << entry.amount
                  << std::setw(12) << entry.balanceAfter << "\n";
    }
    std::cout << "  balance: " << balance_ << "\n";
}

const std::vector<Transaction>& Account::history() const { return history_; }
