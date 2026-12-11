#include "account.h"
#include <iomanip>
#include <iostream>

Account::Account(const std::string& owner, double openingBalance)
    : owner_(owner), balance_(openingBalance) {
    history_.push_back({"open", openingBalance, openingBalance});
}

const std::string& Account::owner() const { return owner_; }

double Account::balance() const { return balance_; }

bool Account::deposit(double amount) {
    if (amount <= 0) {
        return false;
    }
    balance_ += amount;
    history_.push_back({"deposit", amount, balance_});
    return true;
}

bool Account::withdraw(double amount) {
    if (amount <= 0 || amount > balance_) {
        return false;
    }
    balance_ -= amount;
    history_.push_back({"withdraw", amount, balance_});
    return true;
}

bool Account::transferTo(Account& other, double amount) {
    if (&other == this || amount <= 0 || amount > balance_) {
        return false;
    }
    balance_ -= amount;
    history_.push_back({"transfer-out", amount, balance_});
    other.balance_ += amount;
    other.history_.push_back({"transfer-in", amount, other.balance_});
    return true;
}

void Account::applyInterest(double rate) {
    if (rate <= 0) {
        return;
    }
    double interest = balance_ * rate;
    balance_ += interest;
    history_.push_back({"interest", interest, balance_});
}

const std::vector<Transaction>& Account::history() const { return history_; }

void Account::printStatement() const {
    std::cout << "Statement for " << owner_ << "\n";
    std::cout << std::fixed << std::setprecision(2);
    for (const Transaction& t : history_) {
        std::cout << "  " << std::left << std::setw(14) << t.kind
                  << std::right << std::setw(10) << t.amount
                  << std::setw(12) << t.balanceAfter << "\n";
    }
    std::cout << "  balance: " << balance_ << "\n";
}
