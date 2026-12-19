// words_equal (the 4/8-byte overlapping loads of detail::bytes_equal, without its 32-byte cutoff) against memcmp,
// for 1024 equal string pairs of one length (x/0) or of mixed lengths 1..2x (x/1).
#include <benchmark/benchmark.h>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

static inline __attribute__((always_inline)) bool words_equal(const char* x, const char* y, std::size_t n) noexcept
{
    const auto load8 = [](const char* p) { std::uint64_t v = 0; std::memcpy(&v, p, 8); return v; };
    const auto load4 = [](const char* p) { std::uint32_t v = 0; std::memcpy(&v, p, 4); return v; };
    if (n >= 8)
    {
        for (std::size_t i = 0; i + 8 < n; i += 8)
            if (load8(x + i) != load8(y + i)) return false;
        return load8(x + n - 8) == load8(y + n - 8);
    }
    if (n >= 4) return load4(x) == load4(y) && load4(x + n - 4) == load4(y + n - 4);
    for (std::size_t i = 0; i < n; ++i) if (x[i] != y[i]) return false;
    return true;
}

struct Data { std::vector<std::string> a, b; };
static Data make(std::size_t len, bool mixed)
{
    Data d; std::uint64_t s = 42;
    for (int i = 0; i < 1024; ++i)
    {
        s = s * 6364136223846793005ULL + 1442695040888963407ULL;
        std::size_t n = mixed ? 1 + (s >> 33) % (2 * len) : len;   // mixed: lengths 1..2*len
        std::string x(n, 'a');
        for (std::size_t k = 0; k < n; ++k) x[k] = static_cast<char>('a' + ((s >> (k % 50)) + k) % 26);
        d.a.push_back(x); d.b.push_back(x);
    }
    return d;
}
template<bool Words>
static void BM(benchmark::State& st)
{
    const Data d = make(static_cast<std::size_t>(st.range(0)), st.range(1) != 0);
    for (auto _ : st)
    {
        unsigned c = 0;
        for (std::size_t i = 0; i < d.a.size(); ++i)
        {
            const auto& x = d.a[i]; const auto& y = d.b[i];
            benchmark::DoNotOptimize(x.data()); benchmark::DoNotOptimize(y.data());
            c += Words ? words_equal(x.data(), y.data(), x.size()) : (std::memcmp(x.data(), y.data(), x.size()) == 0);
        }
        benchmark::DoNotOptimize(c);
    }
}
#define ARGS ->ArgsProduct({{4, 8, 12, 16, 24, 32, 48, 64, 96, 128, 256}, {0, 1}})
BENCHMARK(BM<true>) ARGS;
BENCHMARK(BM<false>) ARGS;
BENCHMARK_MAIN();
