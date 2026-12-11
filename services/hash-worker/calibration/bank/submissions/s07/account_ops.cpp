#include "account.h"

bool Account::withdraw(double value) {
    if (value > balance_ || value <= 0)
        return false;
    balance_ = balance_ - value;
    history_.push_back({"withdraw", value, balance_});
    return true;
}

bool Account::deposit(double value) {
    if (value <= 0)
        return false;
    balance_ = balance_ + value;
    history_.push_back({"deposit", value, balance_});
    return true;
}

void Account::applyInterest(double factor) {
    if (factor <= 0)
        return;
    double bonus = balance_ * factor;
    balance_ = balance_ + bonus;
    history_.push_back({"interest", bonus, balance_});
}

bool Account::transferTo(Account& dest, double value) {
    if (value > balance_ || value <= 0 || &dest == this)
        return false;
    balance_ = balance_ - value;
    history_.push_back({"transfer-out", value, balance_});
    dest.balance_ = dest.balance_ + value;
    dest.history_.push_back({"transfer-in", value, dest.balance_});
    return true;
}
