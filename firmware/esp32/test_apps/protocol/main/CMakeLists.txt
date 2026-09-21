idf_component_register(
    SRCS
        "test_protocol.c"
        "../../../main/rlb_config.c"
        "../../../main/rlb_protocol.c"
        "../../../main/rlb_provisioning.c"
    INCLUDE_DIRS "../../../main"
    REQUIRES esp_timer json nvs_flash unity
)
