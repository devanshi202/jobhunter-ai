package com.jobautomation.match;

import com.jobautomation.job.JobPosting;
import com.jobautomation.job.JobPostingRepository;
import com.jobautomation.resume.ResumeService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.*;
import java.util.regex.Pattern;

/**
 * Skill demand in the current hiring pool — the analyse_jd_keywords.py idea,
 * live in the app: word-boundary scan of a skill vocabulary across all
 * active, unapplied, unclosed JDs, ranked by JD count and split into
 * skills already on the resume (revise first) vs gaps (learn list).
 */
@Service
public class SkillDemandService {
    private static final Logger log = LoggerFactory.getLogger(SkillDemandService.class);

    private static final List<String> VOCAB = List.of(
            "Java", "Spring Boot", "Spring MVC", "Spring Data", "Spring Cloud", "Spring Security",
            "Microservices", "REST API", "REST APIs", "Hibernate", "JPA", "SQL", "PostgreSQL", "MySQL",
            "MongoDB", "Redis", "NoSQL", "Kafka", "RabbitMQ", "Elasticsearch", "Docker", "Kubernetes",
            "AWS", "Azure", "GCP", "Jenkins", "CI/CD", "Git", "Maven", "Gradle", "JUnit", "Mockito", "TDD",
            "Postman", "Agile", "Scrum", "JIRA", "Design Patterns", "SOLID", "Multithreading",
            "Data Structures", "Algorithms", "System Design", "OAuth", "OAuth2", "JWT", "GraphQL", "gRPC",
            "WebSocket", "Python", "JavaScript", "TypeScript", "React", "Angular", "Node.js",
            "OpenAPI", "Swagger", "Terraform", "Lambda", "EC2", "S3", "Linux",
            "Log Analysis", "Code Review", "Debugging", "Performance Optimization",
            "Root Cause Analysis", "API Testing");

    private static final Map<String, Pattern> PATTERNS = new LinkedHashMap<>();

    static {
        for (String skill : VOCAB) {
            PATTERNS.put(skill, Pattern.compile("\\b" + Pattern.quote(skill) + "\\b", Pattern.CASE_INSENSITIVE));
        }
    }

    private final JobPostingRepository jobPostingRepository;
    private final ResumeService resumeService;

    public SkillDemandService(JobPostingRepository jobPostingRepository, ResumeService resumeService) {
        this.jobPostingRepository = jobPostingRepository;
        this.resumeService = resumeService;
    }

    private static boolean mentions(String text, Pattern pattern) {
        return text != null && pattern.matcher(text).find();
    }

    @Transactional(readOnly = true)
    public Map<String, Object> skillDemand() {
        long start = System.currentTimeMillis();
        List<String> jdTexts = jobPostingRepository.findAll().stream()
                .filter(j -> Boolean.TRUE.equals(j.getIsActive()))
                .filter(j -> !Boolean.TRUE.equals(j.getApplied()))
                .filter(j -> !Boolean.TRUE.equals(j.getClosed()))
                .filter(j -> j.getDescription() != null && j.getDescription().length() > 50)
                .map(j -> (j.getTitle() == null ? "" : j.getTitle()) + ". " + j.getDescription())
                .toList();

        String resumeText = resumeService.getLatestResume()
                .map(resumeService::buildMatchText)
                .orElse("");
        List<Map<String, Object>> inResume = new ArrayList<>();
        List<Map<String, Object>> missing = new ArrayList<>();
        for (Map.Entry<String, Pattern> e : PATTERNS.entrySet()) {
            int count = 0;
            for (String text : jdTexts) {
                if (mentions(text, e.getValue())) count++;
            }
            if (count == 0) continue;
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("skill", e.getKey());
            row.put("count", count);
            row.put("pct", jdTexts.isEmpty() ? 0 : Math.round(count * 1000.0 / jdTexts.size()) / 10.0);
            if (mentions(resumeText, e.getValue())) {
                inResume.add(row);
            } else {
                missing.add(row);
            }
        }
        Comparator<Map<String, Object>> byCount =
                Comparator.comparingInt((Map<String, Object> r) -> (Integer) r.get("count")).reversed();
        inResume.sort(byCount);
        missing.sort(byCount);

        log.info("[Skills] Scanned {} JDs x {} skills in {} ms", jdTexts.size(), PATTERNS.size(),
                System.currentTimeMillis() - start);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("totalJobs", jdTexts.size());
        out.put("inResume", inResume);
        out.put("missing", missing);
        return out;
    }
}
