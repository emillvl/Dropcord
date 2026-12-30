#include "app.hpp"

#include "clipboard.hpp"

#include <algorithm>
#include <format>
#include <map>
#include <thread>

namespace drop {
namespace {

struct Failure {
    Exit code;
    std::string message;
};

struct Job {
    std::optional<Resolution> result;
    std::optional<Failure> error;
};

struct Item {
    std::size_t job;
    std::vector<const Candidate*> variants;
    std::optional<Delivered> delivered;
    std::optional<Failure> error;
};

template<class Operation>
void for_jobs(std::size_t count, Operation operation) {
    std::atomic_size_t next = 0;
    std::vector<std::jthread> workers;
    for (std::size_t worker = 0; worker < std::min<std::size_t>(count, 3); ++worker) {
        workers.emplace_back([&] {
            std::optional<Http> http;
            for (;;) {
                const auto index = next.fetch_add(1, std::memory_order_relaxed);
                if (index >= count) {
                    return;
                }
                operation(index, http);
            }
        });
    }
}

template<class Operation>
void capture(std::optional<Failure>& failure, Operation operation) {
    try {
        check_cancelled();
        operation();
    } catch (const Error& error) {
        failure = Failure{error.code, error.what()};
    } catch (const std::exception&) {
        failure = Failure{Exit::internal, "Unexpected internal failure."};
    }
}

std::string prefix(std::size_t index, std::size_t count) {
    return count > 1 ? std::format("[{}] ", index + 1) : "";
}

void credit(const Candidate& candidate) {
    if (!candidate.credit.empty() || !candidate.license.empty()) {
        const auto creator = display_text(candidate.credit);
        const auto license = display_text(candidate.license);
        print("Source credit: " + creator + (creator.empty() || license.empty() ? "" : " | ") +
              license + "\n");
    }
}

void show_info(const Resolution& result, std::size_t index, std::size_t count) {
    const auto label = display_text(result.title);
    print(prefix(index, count) + result.source + (label.empty() ? "" : " | " + label) + '\n');
    for (const auto& candidate : result.candidates) {
        print("  " + describe(candidate) + "\n");
        credit(candidate);
    }
}

void select(std::vector<Item>& items, std::size_t start, bool all) {
    if (items.size() == start) {
        return;
    }
    if (all || items.size() <= start + 1) {
        return;
    }
    const auto& best = *items[start].variants.front();
    auto count = std::size_t{1};
    while (start + count < items.size() &&
           items[start + count].variants.front()->relevance == best.relevance && count < 8) {
        ++count;
    }
    std::size_t selected = 0;
    if (count > 1 && is_console(true) && is_console()) {
        for (std::size_t index = 0; index < count; ++index) {
            print(std::format("  {}. {}\n", index + 1, describe(*items[start + index].variants.front())));
        }
        print("Select media [1]: ");
        wchar_t input[64]{};
        DWORD read = 0;
        if (!ReadConsoleW(GetStdHandle(STD_INPUT_HANDLE), input, static_cast<DWORD>(std::size(input)),
                          &read, nullptr)) {
            check_cancelled();
            throw Error(Exit::usage, "Could not read the selection.");
        }
        check_cancelled();
        const auto answer = utf8(std::wstring_view(input, read));
        if (!trim(answer).empty()) {
            const auto choice = number(answer);
            if (!choice || *choice == 0 || *choice > count) {
                throw Error(Exit::usage, "The media selection was out of range.");
            }
            selected = static_cast<std::size_t>(*choice - 1);
        }
    }
    if (selected != 0) {
        items[start] = std::move(items[start + selected]);
    }
    items.resize(start + 1);
}

std::vector<Item> make_items(std::vector<Job>& jobs, bool all) {
    std::vector<Item> items;
    for (std::size_t job = 0; job < jobs.size(); ++job) {
        if (!jobs[job].result) {
            continue;
        }
        const auto start = items.size();
        std::map<std::string, std::size_t> index_of;
        for (const auto& candidate : jobs[job].result->candidates) {
            const auto [position, inserted] = index_of.try_emplace(candidate.item, items.size());
            if (inserted) {
                items.push_back(Item{job, {}, {}, {}});
            }
            items[position->second].variants.push_back(&candidate);
        }
        select(items, start, all);
    }
    return items;
}

void download_item(Item& item, Http& http, const Scope& scope, const std::optional<fs::path>& output,
                   std::string_view label, bool interactive) {
    const Candidate* used = nullptr;
    std::exception_ptr failure;
    auto last_update = std::chrono::steady_clock::time_point{};
    const Progress progress = [&](std::uint64_t received, std::optional<std::uint64_t> total) {
        if (!interactive) {
            return;
        }
        const auto now = std::chrono::steady_clock::now();
        if (now - last_update >= std::chrono::milliseconds(750) || (total && received == *total)) {
            last_update = now;
            const auto amount = total && *total != 0
                ? std::format("{:.0f}%", 100.0 * static_cast<double>(received) / static_cast<double>(*total))
                : bytes_label(received);
            print(std::string(label) + "Downloading: " + amount + "\n");
        }
    };
    for (const auto* variant : item.variants) {
        try {
            item.delivered = download(http, scope, *variant, output, progress);
            used = variant;
            break;
        } catch (const Error& error) {
            if (error.code != Exit::unsupported && error.code != Exit::media) {
                throw;
            }
            failure = std::current_exception();
        }
    }
    if (!used && failure) {
        std::rethrow_exception(failure);
    }
    if (used && (!used->credit.empty() || !used->license.empty())) {
        credit(*used);
    }
}

std::size_t clean_outputs(const std::optional<fs::path>& custom = {}) {
    if (custom) {
        return clean_parts(*custom);
    }
    return clean_parts(output_folder(Kind::image)) + clean_parts(output_folder(Kind::video)) +
           clean_parts(output_folder(Kind::audio));
}

void auto_clean(const Options& options) {
    try {
        clean_clipboard_cache();
    } catch (const Error& error) {
        if (error.code == Exit::cancelled) {
            throw;
        }
    }
    if (options.mode == Mode::save) {
        clean_outputs(options.output);
    }
}

}  // namespace

int run(Options options) {
    if (options.mode == Mode::clean) {
        const auto partials = clean_outputs();
        const auto cache = clean_clipboard_cache();
        print(std::format("Removed {} expired temporary files.\n", partials + cache));
        return 0;
    }
    if (options.urls.empty()) {
        options.urls.push_back(clipboard_url());
    }
    if (options.mode != Mode::info) {
        auto_clean(options);
    }
    const Curl curl;
    const auto count = options.urls.size();
    const auto interactive = is_console();
    if (interactive) {
        print("Resolving media...\n");
    }
    std::vector<Job> jobs(count);
    for_jobs(count, [&](std::size_t index, std::optional<Http>& http) {
        auto& job = jobs[index];
        capture(job.error, [&] {
            const auto url = Url::parse(options.urls[index]);
            if (!http) {
                http.emplace();
            }
            job.result = resolve(*http, Scope(url), url, options.mode == Mode::info);
            rank_candidates(job.result->candidates);
        });
    });
    check_cancelled();

    Exit status = Exit::success;
    const auto report = [&](const Failure& failure, std::size_t index) {
        if (status == Exit::success) {
            status = failure.code;
        }
        print(prefix(index, count) + "Error: " + failure.message + "\n", true);
    };
    for (std::size_t index = 0; index < count; ++index) {
        if (jobs[index].error) {
            report(*jobs[index].error, index);
        } else if (options.mode == Mode::info) {
            show_info(*jobs[index].result, index, count);
        }
    }
    if (options.mode == Mode::info || (options.mode == Mode::copy && status != Exit::success)) {
        return static_cast<int>(status);
    }

    auto items = make_items(jobs, options.all);
    std::optional<ClipboardBatch> batch;
    auto destination = options.output;
    if (options.mode == Mode::copy && !items.empty()) {
        if (items.size() > 512) {
            throw Error(Exit::usage, "Copy at most 512 files in one invocation.");
        }
        batch.emplace();
        destination = batch->directory();
    }
    for_jobs(items.size(), [&](std::size_t index, std::optional<Http>& http) {
        auto& item = items[index];
        capture(item.error, [&] {
            if (!http) {
                http.emplace();
            }
            const auto label = prefix(item.job, count);
            download_item(item, *http, Scope(jobs[item.job].result->original), destination, label, interactive);
        });
    });
    std::vector<Delivered> files;
    for (const auto& item : items) {
        if (item.error) {
            if (item.error->code != Exit::cancelled) {
                report(*item.error, item.job);
            }
        } else if (item.delivered && batch) {
            files.push_back(*item.delivered);
        } else if (item.delivered) {
            print(prefix(item.job, count) + "Saved: " + utf8(item.delivered->path.native()) + "\n");
        }
    }
    check_cancelled();
    if (batch && status == Exit::success) {
        copy_media(files, *batch);
        print("Copied to clipboard.\n");
    }
    return static_cast<int>(status);
}

}  // namespace drop
