#pragma once

#include <cstdlib>
#include <string>
#include <string_view>
#include <vector>

namespace team_app::vtparse {

struct Sequence {
    enum class Kind {
        Print,
        Control,
        Escape,
        Csi,
        Osc,
    };

    Kind kind = Kind::Control;
    char final_char = '\0';
    char ch = '\0';
    bool private_mode = false;
    std::vector<int> params;
    std::string data;
};

class Parser {
public:
    enum class State {
        Ground,
        Escape,
        Csi,
        Osc,
        OscEscape,
        EscapeIntermediate,
    };

    template <typename Handler>
    void feed(std::string_view bytes, Handler&& handler) {
        for (unsigned char uc : bytes) {
            char ch = static_cast<char>(uc);
            switch (state_) {
            case State::Ground:
                if (ch == '\x1b') {
                    resetSequence();
                    state_ = State::Escape;
                } else if (isPrintable(ch) || ch == '\n' || ch == '\r' || ch == '\b' || ch == '\t') {
                    Sequence seq;
                    seq.kind = isPrintable(ch) ? Sequence::Kind::Print : Sequence::Kind::Control;
                    seq.ch = ch;
                    handler(seq);
                }
                break;

            case State::Escape:
                if (ch == '[') {
                    resetSequence();
                    seq_.kind = Sequence::Kind::Csi;
                    state_ = State::Csi;
                } else if (ch == ']') {
                    resetSequence();
                    seq_.kind = Sequence::Kind::Osc;
                    state_ = State::Osc;
                } else if (ch == '(' || ch == ')' || ch == '*' || ch == '+') {
                    resetSequence();
                    seq_.kind = Sequence::Kind::Escape;
                    seq_.final_char = ch;
                    state_ = State::EscapeIntermediate;
                } else {
                    Sequence seq;
                    seq.kind = Sequence::Kind::Escape;
                    seq.final_char = ch;
                    handler(seq);
                    state_ = State::Ground;
                }
                break;

            case State::EscapeIntermediate: {
                Sequence seq;
                seq.kind = Sequence::Kind::Escape;
                seq.final_char = ch;
                handler(seq);
                state_ = State::Ground;
                break;
            }

            case State::Csi:
                if (ch == '?') {
                    seq_.private_mode = true;
                } else if ((ch >= '0' && ch <= '9') || ch == ';') {
                    appendCsiChar(ch);
                } else if (ch >= '@' && ch <= '~') {
                    flushCsiParams();
                    seq_.final_char = ch;
                    handler(seq_);
                    resetSequence();
                    state_ = State::Ground;
                }
                break;

            case State::Osc:
                if (ch == '\a') {
                    handler(seq_);
                    resetSequence();
                    state_ = State::Ground;
                } else if (ch == '\x1b') {
                    state_ = State::OscEscape;
                } else {
                    seq_.data.push_back(ch);
                }
                break;

            case State::OscEscape:
                if (ch == '\\') {
                    handler(seq_);
                    resetSequence();
                    state_ = State::Ground;
                } else {
                    seq_.data.push_back('\x1b');
                    seq_.data.push_back(ch);
                    state_ = State::Osc;
                }
                break;
            }
        }
    }

private:
    static bool isPrintable(char ch) {
        return static_cast<unsigned char>(ch) >= 0x20 && ch != 0x7f;
    }

    void resetSequence() {
        seq_ = {};
        current_param_.clear();
    }

    void appendCsiChar(char ch) {
        if (ch == ';') {
            flushOneParam();
        } else {
            current_param_.push_back(ch);
        }
    }

    void flushOneParam() {
        if (current_param_.empty()) {
            seq_.params.push_back(0);
        } else {
            seq_.params.push_back(std::atoi(current_param_.c_str()));
            current_param_.clear();
        }
    }

    void flushCsiParams() {
        if (!current_param_.empty() || seq_.params.empty()) {
            flushOneParam();
        }
    }

    State state_ = State::Ground;
    Sequence seq_;
    std::string current_param_;
};

} // namespace team_app::vtparse
