#include <algorithm>
#include <charconv>
#include <cstdint>
#include <iostream>
#include <string>
#include <vector>

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);
    std::string line;
    while (std::getline(std::cin, line)) {
        // The harness supplies canonical JSON: {"nums":[...]}.
        const auto begin = line.find('[');
        if (begin == std::string::npos) return 1;
        const char* p = line.data() + begin + 1;
        const char* end = line.data() + line.size();
        std::vector<std::int32_t> nums;
        while (p < end && *p != ']') {
            std::int32_t value;
            const auto token = std::from_chars(p, end, value);
            if (token.ec != std::errc{}) return 1;
            nums.push_back(value);
            p = token.ptr;
            if (p < end && *p == ',') ++p;
        }
        std::sort(nums.begin(), nums.end());
        std::cout << '[';
        for (std::size_t i = 0; i < nums.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << nums[i];
        }
        std::cout << ']' << std::endl;
    }
}
