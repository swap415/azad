#include <charconv>
#include <cstdint>
#include <iostream>
#include <string>
#include <unordered_map>

// The harness supplies canonical JSON: {"nums":[...],"target":...}.
bool solve(const std::string& line) {
    const auto begin = line.find('[');
    const auto target_key = line.find("\"target\":");
    if (begin == std::string::npos || target_key == std::string::npos) return false;

    const char* end = line.data() + line.size();
    std::int32_t target;
    if (std::from_chars(line.data() + target_key + 9, end, target).ec != std::errc{})
        return false;

    std::unordered_map<std::int64_t, int> seen;
    const char* p = line.data() + begin + 1;
    for (int index = 0; p < end && *p != ']'; ++index) {
        std::int32_t value;
        const auto token = std::from_chars(p, end, value);
        if (token.ec != std::errc{}) return false;
        const auto match = seen.find(std::int64_t(target) - value);
        if (match != seen.end()) {
            std::cout << '[' << match->second << ',' << index << ']' << std::endl;
            return true;
        }
        seen[value] = index;
        p = token.ptr;
        if (p < end && *p == ',') ++p;
    }
    return false;
}

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);
    std::string line;
    while (std::getline(std::cin, line)) {
        if (!solve(line)) return 1;
    }
}
